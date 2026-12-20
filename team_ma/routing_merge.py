"""Apply one MA routing decision while preserving native Skill histories."""
from teamEvolver.managed_agents.membership import member_refs

from .discovery import agent_graph, graph_postorder
from .synchronization import update_agent


def selected_refs(agent, ids):
    refs = {}
    for ref in agent.get("skills") or []:
        ident = ref.get("skill_id")
        if ident in ids:
            if ident in refs:
                raise ValueError("方舟成员重复挂载同一归并 Skill")
            refs[ident] = str(ref["version"]) if ref.get("version") is not None else None
    return refs


def graph_expectations(plan, version):
    target, sources = plan["target_ref"], plan["sources"]
    before = {}
    for route in [target, *sources]:
        for agent, pin in route["member_versions"].items():
            before.setdefault(agent, {})[route["skill_id"]] = pin
    def follows_latest(agent):
        if target["version"]:
            return agent in target["member_versions"] and target["member_versions"][agent] is None
        return all(pin is None for pin in before[agent].values())
    after = {agent: {target["skill_id"]: None if follows_latest(agent) else str(version)} for agent in before}
    return before, after


def check_graph(graph, plan, *, version=None, finished=False):
    before, after = graph_expectations(plan, version)
    ids = {r["skill_id"] for r in [plan["target_ref"], *plan["sources"]] if r["skill_id"]}
    if not before.keys() <= graph["agents"].keys():
        raise ValueError("方舟归并涉及的成员已不在当前挂载图中")
    for member, agent in graph["agents"].items():
        actual = selected_refs(agent, ids)
        allowed = [after.get(member, {})] if finished else [before.get(member, {})]
        if not finished and version is not None:
            allowed.append(after.get(member, {}))
        if actual not in allowed:
            raise ValueError("方舟归并涉及的 Skill 挂载已变化，请核对挂载后重试")


async def validate_sources(client, plan):
    for source in plan["sources"]:
        remote = await client.request("GET", f"skills/{source['skill_id']}")
        if remote.get("name") != source["name"] or int(remote.get("latest_version") or 0) != source["version"]:
            raise ValueError("方舟归并来源版本已变化，请重新生成候选")


async def preflight(client, connection, request, plan, checkpoint):
    target, sources = plan["target_ref"], plan["sources"]
    refs = [target, *sources]
    if (plan["connection_id"] != connection["connection_id"] or request["name"] != target["name"]
            or request["skill_id"] != target["skill_id"] or request["base_version"] != target["version"]
            or len({ref["skill_id"] for ref in refs}) != len(refs) or not sources
            or any(ref["connection_id"] != plan["connection_id"] for ref in refs)
            or set(request["agents"]) != {a for ref in refs for a in ref["member_versions"]}):
        raise ValueError("方舟归并发布与原候选不一致")
    await validate_sources(client, plan)
    graph = await agent_graph(client, connection["config"]["entry_agent_id"])
    check_graph(graph, resolved(plan, checkpoint.get("routing_merge_id")),
                version=checkpoint.get("routing_merge_version"))


def resolved(plan, ident):
    return {**plan, "target_ref": {**plan["target_ref"], "skill_id": ident or plan["target_ref"]["skill_id"]}}


async def deploy(client, effects, entry_id, plan, version, task_id):
    await validate_sources(client, plan)
    graph = await agent_graph(client, entry_id)
    check_graph(graph, plan, version=version)
    before, after = graph_expectations(plan, version)
    target = plan["target_ref"]
    routes = [target, *plan["sources"]]
    ids = {r["skill_id"] for r in routes}
    removed = {r["name"] for r in plan["sources"]}
    versions, affected = {}, set(before)
    for member in graph_postorder(graph):
        current = graph["agents"][member]
        entry = member == entry_id
        if any(child.get("id") in affected for child in member_refs(current, entry=entry)):
            affected.add(member)
        if member in affected:
            current_refs = selected_refs(current, ids)
            def verify(agent):
                if selected_refs(agent, ids) not in (before.get(member, {}), after.get(member, {})):
                    raise ValueError("方舟成员挂载在归并发布期间变化")

            desired = {target["name"]: {"id": target["skill_id"], "version": after[member][target["skill_id"]],
                                        "agents": [member]}} if member in after else {}
            previous = {ref["name"]: {"id": ref["skill_id"], "version": current_refs.get(ref["skill_id"]),
                                      "agents": [member] if ref["skill_id"] in current_refs else []} for ref in routes}
            current = await update_agent(client, effects, member, desired, desired, versions, removed, task_id,
                                         previous, entry=entry, verify_current=verify)
        versions[member] = {"id": member, "version": str(current["version"])}
    readback = await agent_graph(client, entry_id)
    check_graph(readback, plan, version=version, finished=True)
    await validate_sources(client, plan)
    floating = {member for member, refs in after.items() if refs[target["skill_id"]] is None}
    return readback, floating
