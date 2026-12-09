import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from team_ma.discovery import (
    agent_graph,
    cloud_references,
    discover_cloud_skills,
    latest_skill_observation,
    resolve_live_skill_versions,
)
from team_ma.skill_store import CloudSkillProvider


def custom(ident, version):
    return {"type": "custom", "skill_id": ident, "version": version}


def binding(version, agent="root"):
    return {"agents": [agent], "bound_versions": {agent: str(version)}}


class Native:
    def __init__(self, *, ignore_pin=False):
        self.ignore_pin = ignore_pin
        self.requests = []

    async def page(self, path, **params):
        assert path == "sessions" and params["agent_id"] == "root"
        return {"data": [
            {"id": "old", "created_at": "2026-11-23T10:00:00Z", "updated_at": "2026-11-27T10:00:00Z"},
            {"id": "latest", "created_at": "2026-11-24T10:00:00Z"},
            {"id": "test", "created_at": "2026-11-25T10:00:00Z", "tags": ["te-test:probe"]},
            {"id": "replay", "created_at": "2026-11-26T10:00:00Z"},
        ]}

    async def request(self, method, path, *, params=None):
        self.requests.append((path, params))
        assert method == "GET"
        if path == "sessions/latest":
            return {"id": "latest", "agent": {
                "id": "root", "version": 4, "skills": [custom("session", 2)],
                "overridden_fields": ["skills"],
            }}
        if path == "agents/root":
            assert params == {"version": 4}
            return {"id": "root", "version": 5 if self.ignore_pin else 4,
                    "skills": [custom("current", 3)],
                    "multiagent": {"agents": [{"id": "member", "type": "agent", "version": 1}]}}
        if path == "agents/member":
            assert params == {"version": 1}
            return {"id": "member", "version": 1}
        if path.startswith("skills/"):
            ident = path.split("/")[1]
            return {"id": ident, "name": "shared" if ident != "other" else "other", "latest_version": 9}
        raise AssertionError(path)

    async def fetch_version(self, tenant, conn, client, ident, name, version):
        self.requests.append(("bundle:" + ident, version))
        return {"tree_sha256": ident + "-tree"}, {}


def test_current_id_only_binding_reads_native_head_without_inventing_a_pin():
    class IDOnlyNative(Native):
        async def request(self, method, path, *, params=None):
            if path == "agents/root" and params == {}:
                return {"id": "root", "version": 5,
                        "skills": [{"type": "custom", "skill_id": "session"}],
                        "multiagent": {"agents": [{"id": "member", "type": "agent", "version": 1}]}}
            if path == "agents/member":
                assert params == {"version": 1}
                return {"id": "member", "version": 1, "skills": [custom("session", 3)]}
            return await super().request(method, path, params=params)

    async def run():
        native = IDOnlyNative()
        graph = await agent_graph(native, "root")
        session_refs, _ = await latest_skill_observation(native, "root", {"replay"})
        skills = await discover_cloud_skills(native, "tenant", {}, native, cloud_references(graph), session_refs, {})
        skill = skills["shared"]
        assert set(skill["agents"]) == {"root", "member"}
        assert skill["latest_version"] == "9"
        assert skill["bound_versions"] == {"root": "9", "member": "3"}
        assert skill["latest_agents"] == ["root"]
        assert skill["bound_version"] is None
        assert skill["session_bound_versions"] == {"root": "2", "member": "3"}
        assert resolve_live_skill_versions(
            skill["bound_versions"], skill["latest_agents"], 10,
        ) == ({"root": "10", "member": "3"}, None)
        assert ("bundle:session", 9) in native.requests
        assert "version" not in graph["agents"]["root"]["skills"][0]

    asyncio.run(run())


def test_latest_session_id_wins_over_current_and_cached_id_without_rebinding_agent():
    async def run():
        native = Native()
        refs, observed = await latest_skill_observation(native, "root", {"replay"})
        assert observed["session_id"] == "latest"
        assert refs == {"session": binding(2)}
        skills = await discover_cloud_skills(
            native, "tenant", {}, native, {"current": binding(3), "other": binding(1)}, refs,
            {"shared": {"id": "cached", "name": "shared", "desired_agents": ["root"]}},
        )
        shared = skills["shared"]
        assert shared["id"] == "session"
        assert shared["latest_version"] == "9" and shared["session_bound_versions"] == {"root": "2"}
        assert shared["agents"] == [] and "desired_agents" not in shared
        assert skills["other"]["id"] == "other"
        assert ("bundle:current", 9) not in native.requests
        assert ("skills/cached", None) not in native.requests
    asyncio.run(run())


def test_two_same_name_ids_in_latest_session_require_resolution():
    async def run():
        native = Native()
        with pytest.raises(ValueError, match="without a unique Session"):
            await discover_cloud_skills(native, "tenant", {}, native, {},
                                        {"session": binding(2), "current": binding(3, "member")}, {})
    asyncio.run(run())


def test_latest_business_session_requires_pinned_agent_readback():
    async def run():
        with pytest.raises(ValueError, match="pinned Agent version"):
            await latest_skill_observation(Native(ignore_pin=True), "root", {"replay"})
    asyncio.run(run())


@pytest.mark.asyncio
@pytest.mark.parametrize("deleted", [False, True])
async def test_retirement_keeps_historical_identity_without_requerying_ma(deleted):
    native = Native()
    previous = {"shared": {"id": "session", "name": "shared", "latest_version": "9", "deleted": deleted}}
    config = {"detail": {"retired_skill_ids": [] if deleted else ["session"]}}
    skills = await discover_cloud_skills(native, "studio", config, native, {}, {"session": binding(2)}, previous)
    assert skills["shared"]["status"] == ("deleted" if deleted else "retired")
    assert skills["shared"]["id"] == "session" and skills["shared"]["agents"] == []
    assert not native.requests
    if not deleted:
        foreign = await discover_cloud_skills(native, "other", {}, native,
                                              {"session": binding(3)}, {}, previous)
        assert foreign["shared"]["agents"] == ["root"] and foreign["shared"]["status"] == "managed"


@pytest.mark.asyncio
async def test_evolution_mount_check_uses_current_graph_instead_of_historical_binding(monkeypatch):
    class Live(Native):
        skills = []

        async def request(self, method, path, *, params=None):
            assert (method, path, params) == ("GET", "agents/root", {})
            return {"id": "root", "version": 6, "skills": self.skills}

    live = Live()

    @asynccontextmanager
    async def client(tenant, connection):
        assert tenant == "studio" and connection["connection_id"] == "studio"
        yield live

    provider = object.__new__(CloudSkillProvider)
    monkeypatch.setattr(provider, "client", client)
    scope = SimpleNamespace(tenant="studio", bindings={"shared": {
        "connection": {"connection_id": "studio", "enabled": True, "config": {"entry_agent_id": "root"}},
        "record": {"id": "session", "agents": ["root"], "session_bound_versions": {"root": "5"}},
    }})
    assert not await provider.is_mounted(scope, "shared")
    live.skills = [custom("different-resource", 5)]
    assert not await provider.is_mounted(scope, "shared")
    live.skills = [{"type": "custom", "skill_id": "session"}]
    assert await provider.is_mounted(scope, "shared")
