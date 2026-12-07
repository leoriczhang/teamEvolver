"""Read the live, pinned MA Prompt contract without exposing unrelated configuration."""

from contextlib import asynccontextmanager

from teamEvolver.managed_agents import MAClient

from .repository import MARepository
from .schemas import digest


@asynccontextmanager
async def client_for(services, tenant, connection):
    config = connection["config"]
    async with services.tx.tenant_tx(tenant) as conn:
        token = await services.extras["secret_repo"].resolve(conn, secret_ref=config["ma_secret_ref"])
    factory = services.extras.get("ma_client_factory") or MAClient
    async with factory(config["ma_base_url"], token) as client:
        yield client


def agent_prompt(agent_id, agent):
    text = agent.get("system")
    if (agent.get("id") != agent_id or agent.get("version") is None
            or not isinstance(text, str)):
        return None
    return {"id": agent_id, "version": str(agent["version"]), "system": text, "sha256": digest(text)}


def skill_contract(connection_id, graph, skill_id):
    owners = set()
    for ident, agent in sorted(graph["agents"].items()):
        if any(ref.get("type") == "custom" and ref.get("skill_id") == skill_id
               for ref in agent.get("skills") or []):
            owners.add(ident)
    if not owners:
        return {}
    entry = graph["entry_agent_id"]
    agents = [{**prompt, "binds_skill": ident in owners}
              for ident in sorted(owners | {entry})
              if (prompt := agent_prompt(ident, graph["agents"][ident]))]
    return {"connection_id": connection_id, "entry_agent_id": entry, "agents": agents} if agents else {}


async def current_skill_contract(services, tenant, head):
    from .discovery import agent_graph

    if not head or head.get("backend") != "managed-agents":
        return {}
    ident, skill_id = head.get("connection_id"), head.get("skill_id")
    if not ident or not skill_id:
        return {}
    async with services.tx.tenant_tx(tenant) as conn:
        connection = await MARepository(services.tx).connection(conn, ident)
    if not connection or not connection["enabled"] or not connection["config"].get("prompt_evolution_enabled"):
        return {}
    async with client_for(services, tenant, connection) as client:
        graph = await agent_graph(client, connection["config"]["entry_agent_id"])
    return skill_contract(ident, graph, skill_id)
