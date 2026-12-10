"""Pinned Agent graphs and safe custom Skill takeover."""

from __future__ import annotations

import asyncio
import io
import stat
import zipfile

from team_skills.library.bundle import bundle_tree_sha256
from team_skills.transfer.packages import discover, make_zip, read_zip
from teamEvolver.managed_agents import MAError
from teamEvolver.managed_agents.membership import member_refs

from .environment_observation import business_sessions
from .replay_resources import effective_replay_config, prepare_replay_resources
from .repository import MARepository
from .schemas import digest

LEGACY_SKILL_ID_COLLISION = "Same-name cloud Skill IDs are ambiguous in this connection"


async def agent_graph(client, entry_agent_id, version=None, *, overrides=None, live_readback=False):
    graph, visiting, latest = {}, set(), {}

    async def visit(ident, pinned=None, override=None):
        if ident in visiting:
            raise ValueError("Cyclic MA membership is unsupported")
        if ident in graph and (pinned is not None or ident in latest):
            pinned = latest[ident] if pinned is None else pinned
            if pinned is not None and str(graph[ident]["version"]) != str(pinned):
                raise ValueError("Same Agent is referenced with ambiguous versions")
            return
        value = await client.request("GET", f"agents/{ident}",
                                     params={"version": pinned} if pinned is not None else {})
        if override:
            value.update(override)
        if str(value.get("id")) != ident or value.get("version") is None:
            raise ValueError("MA Agent snapshot missing ID or version")
        if pinned is not None and str(value["version"]) != str(pinned):
            raise ValueError("MA readback did not return the pinned Agent version")
        if pinned is None:
            latest[ident] = value["version"]
        if ident in graph:
            if str(graph[ident]["version"]) != str(value["version"]):
                raise ValueError("Same Agent is referenced with ambiguous versions")
            return
        members = member_refs(value, entry=ident == entry_agent_id)
        if len(members) > 20 or len(value.get("skills") or []) > 50:
            raise ValueError("MA member or Skill limit exceeded")
        visiting.add(ident)
        for member in members:
            if member.get("type") == "self":
                continue
            if not member.get("id") or (member.get("version") is None and version is not None and not live_readback):
                raise ValueError("MA member must pin an ID and version")
            await visit(member["id"], member.get("version"))
        visiting.remove(ident)
        graph[ident] = value

    await visit(entry_agent_id, version, overrides)
    return {"entry_agent_id": entry_agent_id, "agents": graph}


async def session_agent_graph(client, session):
    """Resolve the pinned graph and fail closed on missing binding overrides."""
    ref = session.get("agent") or {}
    if not isinstance(ref, dict) or not ref.get("id") or ref.get("version") is None:
        raise ValueError("Session Agent version is unavailable")
    overrides = {k: v for k, v in ref.items() if k not in
                 {"id", "type", "version", "overridden_fields", "base_agent", "scene", "created_at", "updated_at"}}
    binding_fields = {str(field).split(".")[0] for field in ref.get("overridden_fields") or ()}
    if (binding_fields & {"skills", "multiagent"}) - overrides.keys():
        raise ValueError("Session overrides are unavailable")
    return await agent_graph(client, ref["id"], ref["version"], overrides=overrides)


def cloud_references(graph):
    """Keep ID-only bindings distinct from explicit version pins."""
    refs = {}
    for ident, agent in graph["agents"].items():
        for ref in agent.get("skills") or []:
            if ref.get("type") == "custom":
                value = refs.setdefault(ref["skill_id"], {"agents": [], "bound_versions": {}})
                value["agents"].append(ident)
                if ref.get("version") is not None:
                    value["bound_versions"][ident] = str(ref["version"])
    return refs


async def latest_skill_observation(client, entry_agent_id, excluded):
    async for session, created in business_sessions(client, entry_agent_id, excluded):
        graph = await session_agent_graph(client, session)
        return cloud_references(graph), {
            "session_id": session["id"], "created_at": created.isoformat(),
            "agent_id": entry_agent_id, "agent_version": str(session["agent"]["version"]),
        }
    return {}, None


def graph_postorder(graph):
    """Recompute order after JSON persistence (canonical storage sorts keys)."""
    ordered, visiting, visited = [], set(), set()

    def visit(ident):
        if ident in visiting:
            raise ValueError("Cyclic MA graph")
        if ident in visited:
            return
        visiting.add(ident)
        for child in member_refs(graph["agents"][ident], entry=ident == graph["entry_agent_id"]):
            if child.get("type") != "self":
                visit(child["id"])
        visiting.remove(ident)
        visited.add(ident)
        ordered.append(ident)
    visit(graph["entry_agent_id"])
    return ordered


def read_skill_zip(data):
    if len(data) > 30 * 1024 * 1024:
        raise ValueError("MA ZIP exceeds 30 MiB")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if sum(not e.is_dir() for e in entries) > 500 or sum(e.file_size for e in entries) > 64 * 1024 * 1024:
            raise ValueError("MA package exceeds 500 files or 64 MiB expanded bytes")
        if any(stat.S_ISLNK(e.external_attr >> 16) for e in entries):
            raise ValueError("MA package contains a symbolic link")
    files = read_zip(data)
    roots = {path.split("/", 1)[0] for path in files}
    if len(roots) != 1 or sum(path.endswith("/SKILL.md") for path in files) != 1:
        raise ValueError("MA package must have one top-level Skill and one SKILL.md")
    packages = discover(files)
    if len(packages) != 1:
        raise ValueError("MA package contains multiple Skills")
    return packages[0]


def skill_archive(item):
    if len(item.files) > 500:
        raise ValueError("MA Skill file limit exceeded")
    result = make_zip([item])
    if len(result) > 30 * 1024 * 1024:
        raise ValueError("MA Skill compressed limit exceeded")
    return result


async def discover_connection(task, services, client, connection, operation):
    if services.extras.get("cloud_skill_provider"):
        return await discover_cloud(task, services, client, connection, operation)
    repo, config = MARepository(services.tx), connection["config"]
    checkpoint = operation["checkpoint"]
    graph = checkpoint.get("graph")
    if not graph:
        graph = await agent_graph(client, config["entry_agent_id"])
        environment = await client.request("GET", f"environments/{config['environment_id']}")
        replay_environment, resources = await prepare_replay_resources(
            task, services, client, connection, environment)
        checkpoint = {"graph": graph, "environment": environment, "replay_environment": replay_environment,
                      "replay_resources": resources, "skills": {}}
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            await repo.checkpoint(conn, task.task_id, checkpoint)
    references = {}
    for ident, agent in graph["agents"].items():
        for ref in agent.get("skills") or []:
            if ref.get("type") != "custom":
                continue
            key = str(ref["skill_id"])
            pinned = str(ref["version"])
            existing = references.setdefault(key, {"version": pinned, "agents": []})
            if existing["version"] != pinned:
                raise ValueError("Custom Skill is used with multiple versions; resolve before takeover")
            existing["agents"].append(ident)
    waiting = []
    for ident, ref in references.items():
        item = checkpoint["skills"].get(ident)
        if not item:
            data = await client.download(f"skills/{ident}/versions/{ref['version']}/content")
            package = await asyncio.to_thread(read_skill_zip, data)
            tree = bundle_tree_sha256(package.files)
            # The public import command pins complete bytes into existing transfer storage.
            accepted = await services.extras["ma_import_bundle"](
                task, name=package.name, archive=data, tree_sha256=tree,
                command_id="ma-import:" + digest([task.tenant_id, task.subject_id, ident, ref["version"]])[:40],
            )
            item = {"id": ident, "name": package.name, "version": ref["version"], "source_version": ref["version"],
                    "tree_sha256": tree, "agents": ref["agents"], "transfer_id": accepted.get("command_id"),
                    "team_version": accepted.get("version"), "status": "importing"}
            checkpoint["skills"][ident] = item
        if not item.get("team_version"):
            result = await services.extras["ma_import_result"](task.tenant_id, item["transfer_id"], item["name"],
                                                              item["tree_sha256"])
            if result.get("failed"):
                raise ValueError("Skill import failed: " + item["name"])
            item["team_version"] = result.get("version")
        if not item["team_version"]:
            waiting.append(item["name"])
        else:
            item["status"] = "managed"
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            await repo.checkpoint(conn, task.task_id, checkpoint)
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        for ident, agent in graph["agents"].items():
            await repo.bind(conn, tenant_id=task.tenant_id, connection_id=task.subject_id, kind="agent",
                            name=ident, record={"id": ident, "version": str(agent["version"]),
                                                "name": agent.get("name", ident), "snapshot": agent})
        for item in checkpoint["skills"].values():
            await repo.bind(conn, tenant_id=task.tenant_id, connection_id=task.subject_id,
                            kind="skill", name=item["name"], record=item)
        if waiting:
            await repo.status(conn, task.subject_id, "importing", {"waiting": waiting})
            return {"waiting": True}
        skills = {s["name"]: {k: v for k, v in s.items() if k not in {"transfer_id", "status"}}
                  for s in checkpoint["skills"].values()}
        manifest_hash = digest([(n, s["team_version"], s["tree_sha256"]) for n, s in sorted(skills.items())])
        initial_id = "ma-initial:" + digest([connection["config_hash"], graph, skills])[:40]
        existing = await repo.applied(conn, task.subject_id)
        if existing is None:
            record = {"entry_agent_id": config["entry_agent_id"],
                      "entry_agent_version": str(graph["agents"][config["entry_agent_id"]]["version"]),
                      "agents": {i: {"id": i, "version": str(a["version"]), "name": a.get("name")}
                                 for i, a in graph["agents"].items()},
                      "skills": skills, "environment_id": config["environment_id"],
                      "environment_hash": digest(checkpoint["environment"]["config"]),
                      "environment": checkpoint["environment"], "agent_graph": graph,
                      "connection_revision": connection["revision"], "release_id": initial_id,
                      "manifest_hash": manifest_hash}
            await repo.save_release(conn, tenant_id=task.tenant_id, connection_id=task.subject_id,
                                    release_id=initial_id, manifest_hash=manifest_hash, record=record, status="applied")
        await repo.status(conn, task.subject_id, "ready", {
            "agent_count": len(graph["agents"]), "managed_skill_count": len(skills),
            "replay_resources": checkpoint.get("replay_resources"),
            "replay_capability": replay_capability(
                effective_replay_config(config, checkpoint.get("replay_resources")),
                graph, checkpoint.get("replay_environment")),
        }, synced=True)
        result = {"agent_count": len(graph["agents"]), "managed_skill_count": len(skills), "release_id": initial_id}
        await repo.checkpoint(conn, task.task_id, checkpoint, result)
    return result


async def discover_cloud(task, services, client, connection, operation):
    """Observe the current cloud graph; never import or publish a TE copy."""
    repo, config = MARepository(services.tx), connection["config"]
    graph = await agent_graph(client, config["entry_agent_id"])
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        previous = {r["logical_name"]: r["record"]
                    for r in await repo.all_resources(conn, task.subject_id, kind="skill")}
        excluded = await repo.replay_session_ids(conn, task.subject_id)
    session_refs, observation = await latest_skill_observation(client, config["entry_agent_id"], excluded)
    skills = await discover_cloud_skills(
        services.extras["cloud_skill_provider"], task.tenant_id, connection, client,
        cloud_references(graph), session_refs, previous,
    )
    environment = await client.request("GET", f"environments/{config['environment_id']}")
    replay_environment, resources = await prepare_replay_resources(task, services, client, connection, environment)
    checkpoint = {"graph": graph, "environment": environment,
                  "replay_environment": replay_environment, "replay_resources": resources, "skills": skills}
    skill_count = sum(not (item.get("deleted") or item.get("evolution_retired")) for item in skills.values())
    manifest_hash = digest([(n, s["id"], s["latest_version"], s["bound_versions"])
                            for n, s in sorted(skills.items())])
    release_id = "ma-cloud:" + digest([connection["config_hash"], graph, skills, environment])[:40]
    record = {
        "entry_agent_id": config["entry_agent_id"],
        "entry_agent_version": str(graph["agents"][config["entry_agent_id"]]["version"]),
        "agents": {i: {"id": i, "version": str(a["version"]), "name": a.get("name")}
                   for i, a in graph["agents"].items()},
        "skills": skills, "environment_id": environment["id"], "environment": environment,
        "environment_hash": digest(environment["config"]), "agent_graph": graph,
        "connection_revision": connection["revision"], "release_id": release_id,
        "manifest_hash": manifest_hash, "skill_backend": "managed-agents", "readback_verified": True,
    }
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        changed = services.extras.get("cloud_skill_changed")
        unmounted = services.extras.get("cloud_skill_unmounted")
        for name, item in skills.items():
            old = previous.get(name, {})
            if (old.get("skill_backend") != "managed-agents"
                    or old.get("id") != item.get("id")
                    or old.get("deleted", False) != item.get("deleted", False)):
                item["evolution_reset_at"] = (await conn.fetchval("SELECT clock_timestamp()")).isoformat()
                if changed:
                    await changed(conn, task.tenant_id, name, item)
            if unmounted and item.get("id") and not item.get("deleted") and not item.get("agents"):
                await unmounted(conn, task.tenant_id, task.subject_id, name, item["id"])
            await repo.bind(conn, tenant_id=task.tenant_id, connection_id=task.subject_id,
                            kind="skill", name=name, record=item)
        for ident, agent in graph["agents"].items():
            await repo.bind(conn, tenant_id=task.tenant_id, connection_id=task.subject_id,
                            kind="agent", name=ident, record={"id": ident, "version": str(agent["version"]),
                                                            "snapshot": agent, "name": agent.get("name", ident)})
        await repo.save_release(conn, tenant_id=task.tenant_id, connection_id=task.subject_id,
                                release_id=release_id, manifest_hash=manifest_hash, record=record, status="applied")
        live = await repo.connection(conn, task.subject_id)
        await repo.status(conn, task.subject_id, live["status"], {
            **live["detail"],
            "agent_count": len(graph["agents"]), "managed_skill_count": skill_count,
            "skill_backend": "managed-agents",
            "skill_binding_observation": observation,
            "replay_resources": resources,
            "replay_capability": replay_capability(
                effective_replay_config(config, resources), graph, replay_environment),
        }, synced=True)
        await repo.operation_status(conn, task.subject_id, task.kind)
        result = {"agent_count": len(graph["agents"]), "managed_skill_count": skill_count,
                  "release_id": release_id, "skill_backend": "managed-agents"}
        await repo.checkpoint(conn, task.task_id, checkpoint, result)
    return result


async def discover_cloud_skills(provider, tenant_id, connection, client, refs, session_refs, previous):
    """Use the latest Session to resolve IDs; only the live graph supplies targets."""
    refs = dict(refs)
    for ident in session_refs:
        refs.setdefault(ident, {"agents": [], "bound_versions": {}})
    for old in previous.values():
        if old.get("id"):
            refs.setdefault(old["id"], {"agents": [], "bound_versions": {}})
    skills, retired = {}, {}
    retired_ids = set((connection.get("detail") or {}).get("retired_skill_ids") or ())
    previous_by_id = {item["id"]: item for item in previous.values() if item.get("id")}
    precedence = {ident: 2 if ident in session_refs else 1 if ref["agents"] else 0
                  for ident, ref in refs.items()}
    for ident, ref in sorted(refs.items(), key=lambda pair: -precedence[pair[0]]):
        old_id = previous_by_id.get(ident, {})
        if not ref["agents"] and old_id and (old_id.get("deleted") or ident in retired_ids):
            retired[old_id["name"]] = {
                **old_id, **ref, "version": None, "source_version": None, "bound_version": None,
                "latest_agents": [], "evolution_retired": ident in retired_ids,
                "status": "deleted" if old_id.get("deleted") else "retired",
            }
            continue
        selected = skills.get(old_id.get("name"))
        if precedence[ident] == 0 and selected and precedence[selected["id"]] > 0:
            continue
        try:
            remote = await client.request("GET", f"skills/{ident}")
        except MAError as exc:
            if exc.status != 404 or precedence[ident] > 0:
                raise
            if old_id["name"] not in skills:
                skills[old_id["name"]] = {**old_id, **ref, "deleted": True, "status": "deleted"}
            continue
        name, latest = remote["name"], int(remote["latest_version"])
        if name in skills and skills[name]["id"] != ident:
            if precedence[skills[name]["id"]] > precedence[ident]:
                continue
            raise ValueError("Multiple cloud Skill IDs share a name without a unique Session or live binding")
        meta, _ = await provider.fetch_version(tenant_id, connection, client, ident, name, latest)
        old = previous.get(name, {})
        # MA uses the latest Skill version when the Agent omits skills.version.
        # This applies to current bindings only, never to historical Sessions.
        latest_agents = sorted(set(ref["agents"]) - ref["bound_versions"].keys())
        bound_versions, bound = resolve_live_skill_versions(ref["bound_versions"], latest_agents, latest)
        skills[name] = {
            **ref, "bound_versions": bound_versions, "latest_agents": latest_agents,
            "id": ident, "name": name, "version": bound, "source_version": bound,
            "bound_version": bound, "latest_version": str(latest), "tree_sha256": meta["tree_sha256"],
            "skill_backend": "managed-agents", "status": "managed", "deleted": False,
            **({"session_bound_versions": session_refs[ident]["bound_versions"]}
               if ident in session_refs else {}),
            "evolution_reset_at": old.get("evolution_reset_at"),
            **({"desired_agents": old["desired_agents"]} if "desired_agents" in old
               and (not old.get("id") or old["id"] == ident)
               and (ref["agents"] or ident not in session_refs) else {}),
        }
    return {**retired, **skills}


def resolve_live_skill_versions(bound_versions, latest_agents, latest):
    versions_by_agent = {**bound_versions, **dict.fromkeys(latest_agents, str(latest))}
    versions = set(versions_by_agent.values())
    return versions_by_agent, next(iter(versions)) if len(versions) == 1 else None


def mcp_requires_isolation(agent, readonly=None):
    """Disabled MCP declarations cannot invoke external tools."""
    for server in agent.get("mcp_servers") or []:
        name = server.get("name")
        sets = [tool for tool in agent.get("tools") or []
                if tool.get("type") == "mcp_toolset" and tool.get("mcp_server_name") == name]
        if not sets:
            return True
        for toolset in sets:
            if (toolset.get("default_config") or {}).get("enabled") is not False:
                return True
            enabled = {tool.get("name") for tool in toolset.get("configs") or []
                       if tool.get("enabled") is not False}
            allowed = set((readonly or {}).get(digest(server), []))
            if not enabled <= allowed:
                return True
    return False


def replay_capability(config, graph, environment):
    if not config.get("replay_enabled"):
        return {"supported": False, "reason": "disabled"}
    resources = config.get("replay_resources") or {}
    if resources.get("status") not in {None, "ready"}:
        return {"supported": False, "reason": resources.get("reason") or "请重新发现来源环境"}
    if not environment or environment.get("config", {}).get("type") != "cloud":
        return {"supported": False, "reason": "cloud replay Environment required"}
    isolation = config.get("replay_isolation") or {}
    for agent in graph["agents"].values():
        if agent.get("memory") or agent.get("memory_store_id"):
            return {"supported": False, "reason": "persistent Memory snapshot unavailable"}
        if mcp_requires_isolation(agent, config.get("replay_readonly_mcp")) and not isolation.get("mcp"):
            return {"supported": False, "reason": "MCP isolation not configured"}
    # Custom tools are client-executed requests, not executable hosts.
    # Preserve their declarations; the adapter rejects actual invocations.
    custom_tools = sorted({tool.get("name") or "unknown" for agent in graph["agents"].values()
                           for tool in agent.get("tools") or [] if tool.get("type") == "custom"})
    return {"supported": True, "assessment": "configuration_only", "custom_tool_names": custom_tools}
