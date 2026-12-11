import asyncio

import httpx
import pytest

from team_ma import replay_live_skills
from team_ma.discovery import read_skill_zip
from team_skills.library.bundle import bundle_tree_sha256
from teamEvolver.managed_agents import MAClient
from tests.support.managed_agents import skill_zip


def test_online_replay_pins_current_peer_even_if_its_online_binding_is_fixed_to_an_old_version(monkeypatch):
    def ref(ident, version):
        return {"type": "custom", "skill_id": ident, "version": str(version)}

    record = {"connection_id": "one", "target_agents": ["entry"], "environment": {"config": {}},
              "agent_graph": {"entry_agent_id": "entry", "agents": {
                  "entry": {"id": "entry", "version": 1, "model": "original", "system": "original system",
                            "skills": [ref("target", 3), ref("peer", 6)]},
              }}, "skill_bindings": {"core": {"id": "target"}, "peer": {"id": "peer"}}}
    current = {"id": "entry", "version": 2, "model": "different model", "system": "new online system",
               "skills": [ref("target", 4), ref("peer", 7)]}
    archive = skill_zip("core", "Online latest")
    versions, reads = {"target": 4, "peer": 8}, []

    def respond(request):
        assert request.method == "GET"
        path = request.url.path.removeprefix("/api/v3/")
        reads.append(path)
        if path == "agents/entry":
            return httpx.Response(200, json=current)
        if path == "skills/target/versions/4/content":
            return httpx.Response(200, content=archive)
        ident = path.removeprefix("skills/")
        return httpx.Response(200, json={"id": ident, "latest_version": versions[ident]})

    async def client(*args):
        return {"entry_agent_id": "entry"}, MAClient("https://ma.example/api/v3", "token",
                                                      transport=httpx.MockTransport(respond))

    monkeypatch.setattr(replay_live_skills, "_client", client)
    tree = bundle_tree_sha256(read_skill_zip(archive).files)

    async def run():
        policy = {"core": {"skill_id": "target", "version": 4, "tree_sha256": tree}}
        fixed = replay_live_skills.apply_live_skills(
            record, *(await replay_live_skills.read_live_skills(None, "tenant", record, policy)),
        )
        root = fixed["execution_agent_graph"]["agents"]["entry"]
        assert root["skills"] == [ref("target", 4), ref("peer", 8)]
        assert root["model"] == "original" and root["system"] == "original system"
        assert fixed["agent_graph"]["agents"]["entry"]["skills"] == [ref("target", 3), ref("peer", 6)]
        evidence = {"one": {"versions": fixed["live_skill_versions"], "bindings": fixed["live_skill_binding_hash"]}}
        assert await replay_live_skills.check_live_skills(None, "tenant", evidence)
        versions["peer"] = 9
        assert not await replay_live_skills.check_live_skills(None, "tenant", evidence)
        with pytest.raises(ValueError, match="online Skill is v4"):
            await replay_live_skills.read_live_skills(None, "tenant", record, {
                "core": {**policy["core"], "version": 3},
            })
        with pytest.raises(ValueError, match="base files differ"):
            await replay_live_skills.read_live_skills(None, "tenant", record, {
                "core": {**policy["core"], "tree_sha256": "0" * 64},
            })
        assert "skills/target/versions/3/content" not in reads
        assert all("skills/peer/versions" not in path for path in reads)
        current["skills"] = [ref("target", 4)]
        versions["peer"] = 8
        assert not await replay_live_skills.check_live_skills(None, "tenant", evidence)

    asyncio.run(run())


def test_replay_preserves_ark_skills_added_to_the_archived_session():
    archived = {"type": "ark", "skill_id": "archived-platform-skill", "version": "1"}
    custom = {"type": "custom", "skill_id": "studio", "version": "2"}
    live = {**custom, "version": "4", "use_latest": True}
    graph = {"entry_agent_id": "entry", "agents": {"entry": {"skills": [custom, archived]}}}
    current = {"entry_agent_id": "entry", "agents": {"entry": {"skills": [live]}}}
    record = {"agent_graph": graph, "environment": {"config": {}}, "target_agents": ["entry"]}

    fixed = replay_live_skills.apply_live_skills(record, current, {"studio": 5})

    assert fixed["execution_agent_graph"]["agents"]["entry"]["skills"] == [
        {**custom, "version": "5"}, archived,
    ]
    assert fixed["agent_graph"]["agents"]["entry"]["skills"] == [custom, archived]
