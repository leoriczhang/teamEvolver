"""Pin live MA Skill versions while leaving archived execution facts intact."""

import asyncio
import copy

from team_skills.library.bundle import bundle_tree_sha256
from teamEvolver.managed_agents import MAClient
from teamEvolver.managed_agents.membership import member_refs

from .discovery import agent_graph, read_skill_zip
from .repository import MARepository
from .schemas import digest


def _members(agent, entry):
    return sorted((ref["id"], ref.get("type") or "") for ref in member_refs(agent, entry=entry)
                  if ref.get("type") != "self")


def _binding_hash(graph):
    return digest({key: sorted((ref.get("type") or "", ref.get("skill_id") or ref.get("name") or "")
                               for ref in agent.get("skills") or [])
                   for key, agent in graph["agents"].items()})


async def _client(services, tenant_id, connection_id):
    async with services.tx.tenant_tx(tenant_id) as conn:
        connection = await MARepository(services.tx).connection(conn, connection_id)
        if not connection or not connection["enabled"]:
            raise ValueError("Online MA Skill profile is unavailable or disabled")
        config = connection["config"]
        secret = await services.extras["secret_repo"].resolve(conn, secret_ref=config["ma_secret_ref"])
    factory = services.extras.get("ma_client_factory") or MAClient
    return config, factory(config["ma_base_url"], secret)


async def _versions(client, ids):
    async def read(ident):
        head = await client.request("GET", f"skills/{ident}")
        version = str(head.get("latest_version") or "")
        if head.get("id") != ident or not version.isdecimal() or int(version) < 1:
            raise ValueError("An online MA Skill has no verifiable latest version")
        return ident, int(version)

    return dict(await asyncio.gather(*(read(ident) for ident in sorted(ids))))


async def read_live_skills(services, tenant_id, record, policy):
    config, client = await _client(services, tenant_id, record["connection_id"])
    async with client:
        pinned_endpoint = (record.get("config") or {}).get("ma_base_url")
        if pinned_endpoint and config.get("ma_base_url") != pinned_endpoint:
            raise ValueError("The online MA endpoint changed; submit replay for the current connection")
        current = await agent_graph(client, config["entry_agent_id"])
        bindings = record["skill_bindings"]
        target_ids = {name: bindings.get(name, {}).get("id") for name in policy}
        mounted = {ref["skill_id"] for agent in current["agents"].values()
                   for ref in agent.get("skills") or [] if ref.get("type") == "custom"}
        versions = await _versions(client, mounted | {ident for ident in target_ids.values() if ident})
        names = {entry["id"]: name for name, entry in bindings.items() if entry.get("id")}
        for agent in current["agents"].values():
            for ref in agent.get("skills") or []:
                if ref.get("type") != "custom" or ref["skill_id"] in names:
                    continue
                # A live attachment newer than discovery must not let an
                # existing named Skill be treated as a brand-new Candidate.
                data = await client.request("GET", f"skills/{ref['skill_id']}")
                if not data.get("name"):
                    raise ValueError("An online MA Skill binding has not been identified; refresh discovery")
                names[ref["skill_id"]] = data["name"]
        for name in policy:
            mounted_names = {ident for ident in mounted if names.get(ident) == name}
            if mounted_names - {target_ids[name]}:
                raise ValueError(f"{name}: online MA Skill identity changed; refresh discovery before replay")
        for name, pin in policy.items():
            ident = target_ids[name]
            if not ident:
                if pin.get("tree_sha256") or pin.get("skill_id"):
                    raise ValueError(f"{name}: original MA Skill is no longer available; refresh and reconcile")
                continue
            if pin.get("skill_id") and pin["skill_id"] != ident:
                raise ValueError(f"{name}: online MA Skill identity changed; refresh and reconcile")
            latest = versions[ident]
            if not pin.get("tree_sha256") or (pin.get("version") is not None and pin["version"] != latest):
                raise ValueError(f"{name}: online Skill is v{latest}; rebase the changes and run replay again")
            raw = await client.download(f"skills/{ident}/versions/{latest}/content")
            if bundle_tree_sha256(read_skill_zip(raw).files) != pin["tree_sha256"]:
                raise ValueError(f"{name}: base files differ from online v{latest}; rebase before replay")
    return current, versions


def apply_live_skills(record, current, versions):
    historical = record["agent_graph"]
    if (
        current["entry_agent_id"] != historical["entry_agent_id"]
        or current["agents"].keys() != historical["agents"].keys()
        or any(_members(current["agents"][key], key == current["entry_agent_id"])
               != _members(agent, key == historical["entry_agent_id"]) for key, agent in historical["agents"].items())
    ):
        raise ValueError("Online MA Agent topology differs from the original execution; select a matching Case")
    graph = copy.deepcopy(historical)
    for key, agent in graph["agents"].items():
        refs = copy.deepcopy(current["agents"][key].get("skills") or [])
        # Ark can attach a built-in Skill to the Session only. Keep that
        # archived control when the live Agent's Skill list omits it.
        ark_ids = {ref.get("skill_id") for ref in refs if ref.get("type") == "ark"}
        refs.extend(ref for ref in agent.get("skills") or []
                    if ref.get("type") == "ark" and ref.get("skill_id") not in ark_ids)
        for ref in refs:
            if ref.get("type") == "custom":
                ref["version"] = str(versions[ref["skill_id"]])
                ref.pop("use_latest", None)
        agent["skills"] = refs
    return {
        **record, "execution_agent_graph": graph, "live_skill_versions": versions,
        "live_skill_binding_hash": _binding_hash(current),
        "runtime_hash": digest({"agent_graph": graph, "environment": record["environment"].get("config"),
                                "target_agents": sorted(record["target_agents"])}),
    }


async def check_live_skills(services, tenant_id, targets):
    """A long validation cannot approve changes against peers that advanced."""
    for connection_id, pin in targets.items():
        config, client = await _client(services, tenant_id, connection_id)
        async with client:
            graph = await agent_graph(client, config["entry_agent_id"])
            versions = pin["versions"]
            if _binding_hash(graph) != pin["bindings"] or await _versions(client, versions.keys()) != versions:
                return False
    return True
