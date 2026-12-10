"""Opt-in, read-only check against an existing multi-agent MA resource."""
import asyncio
import os

import pytest

from team_ma.discovery import agent_graph, cloud_references
from teamEvolver.managed_agents import MAClient


async def verify_live_discovery(client, entry):
    # Build the oracle from native responses, without using TE's member parser.
    nodes, bindings, details = {}, {}, {}

    async def inspect(ident, pin=None):
        raw = await client.request("GET", f"agents/{ident}", params={} if pin is None else {"version": pin})
        assert raw["id"] == ident and (pin is None or str(raw["version"]) == str(pin))
        if ident in nodes:
            assert nodes[ident] == str(raw["version"])
            return
        nodes[ident] = str(raw["version"])
        mode = raw.get("multiagent") or {}
        details[ident] = {"name": raw["name"], "version": raw["version"], "mode": mode.get("type")}
        for skill in raw.get("skills") or []:
            if skill["type"] == "custom":
                target = bindings.setdefault(skill["skill_id"], {})
                target[ident] = str(skill["version"]) if skill.get("version") is not None else None
        children = []
        if mode.get("type") == "multiagent_20261001":
            group = mode["subagents"]
            if group["type"] == "enabled":
                children = group.get("predefined_agents") or []
        elif ident == entry and mode.get("type") == "coordinator":
            children = mode.get("agents") or []
        for child in children:
            if child["type"] == "agent":
                await inspect(child["id"], child.get("version"))

    await inspect(entry)
    graph = await agent_graph(client, entry)
    assert {k: str(a["version"]) for k, a in graph["agents"].items()} == nodes
    refs = cloud_references(graph)
    assert {k: {a: ref["bound_versions"].get(a) for a in ref["agents"]} for k, ref in refs.items()} == bindings
    assert len(nodes) > 1, "Select an entry with predefined Agent resources"
    child_owners = {owner for owners in bindings.values() for owner in owners} - {entry}
    assert child_owners, "Select a member with a custom Skill"
    skills = {}
    for ident, owners in bindings.items():
        raw = await client.request("GET", f"skills/{ident}")
        assert raw["id"] == ident
        skills[raw["name"]] = {"id": ident, "latest": raw["latest_version"], "bindings": owners}
    return {"agents": details, "skills": skills}


def test_existing_ma_agent_skill_discovery():
    values = [os.getenv(name) for name in ("MA_BASE_URL", "MA_API_KEY", "MA_ENTRY_AGENT_ID")]
    if not all(values):
        pytest.skip("Set MA_BASE_URL, MA_API_KEY and MA_ENTRY_AGENT_ID for the live discovery check")

    async def check():
        async with MAClient(values[0], values[1]) as client:
            await verify_live_discovery(client, values[2])

    asyncio.run(check())
