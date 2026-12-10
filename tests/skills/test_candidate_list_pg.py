"""Compact candidate reads bound database traffic before Python decoding."""
import json
from types import SimpleNamespace

import pytest

from team_ma.queries import disabled_replay_connections
from team_ma.repository import MARepository
from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.config import load_skills_config
from team_skills.evolution.candidate_pipeline import submit_validation
from team_skills.evolution.history import candidate_payload
from teamEvolver.config_runtime import ConfigRepository
from tests.support.candidates import seed_candidate
from tests.support.postgres import _run


@pytest.mark.postgres
def test_compact_list_keeps_metadata_without_loading_evidence(pg_env):
    candidate_id = seed_candidate(pg_env)
    detail = {
        "rationale": "Preserve review metadata",
        "static_validation": {"ok": True},
        "session_evidence": {"transcript": "x" * 1_000_000},
        "replay_cases": [{"messages": "y" * 1_000_000, "provenance": {
            "session_snapshot": {"runtime": {"type": "managed-agents", "connection_id": "studio"}},
        }}],
        "current_skill": {"bundle": "z" * 1_000_000},
        "bundle_diff": {"files": [
            {"path": "references/experience/old.md", "status": "deleted"},
            {"path": "references/experience/topic.md", "status": "added"},
        ]},
    }

    async def check(conn):
        await conn.execute(
            f"UPDATE {pg_env.schema}.skill_candidates SET detail=$2::jsonb WHERE candidate_id=$1",
            candidate_id, json.dumps(detail),
        )
        repo = CandidateRepository(pg_env.tx)
        rows, total = await repo.list(conn, compact=True)
        assert total == 1
        assert rows[0]["detail"] == {
            "rationale": detail["rationale"], "static_validation": detail["static_validation"],
        }
        assert len(json.dumps(rows[0], default=str)) < 2_000
        assert json.loads(rows[0]["changed_paths"]) == ["references/experience/topic.md"]
        async def blockers():
            row = (await repo.list(conn, compact=True))[0][0]
            assert row["case_connection_ids"] == ["studio"]
            return (await candidate_payload(conn, pg_env.tx, row, compact=True,
                                            disabled_replay={"studio": "Studio", "other": "Other"}))["replay_blockers"]
        assert await blockers() == []  # Only reference Markdown changed.
        assert (await repo.require(conn, candidate_id))["detail"] == detail
        assert (await repo.list(conn))[0][0]["detail"] == detail
        detail["bundle_diff"]["files"].append({"path": "scripts/run.py", "status": "deleted"})
        await conn.execute(f"UPDATE {pg_env.schema}.skill_candidates SET detail=$2::jsonb WHERE candidate_id=$1",
                           candidate_id, json.dumps(detail))
        assert await blockers() == [{"connection_id": "studio", "name": "Studio"}]

    _run(pg_env, "default", check)


@pytest.mark.postgres
def test_disabled_connection_blocks_new_run_before_enqueue_and_clears_on_enable(pg_env):
    cid = seed_candidate(pg_env)
    services = SimpleNamespace(tx=pg_env.tx, extras={})
    services.extras["ma_disabled_replay_connections"] = lambda conn: disabled_replay_connections(services, conn)

    async def check(conn):
        ma = MARepository(pg_env.tx)
        config = {"display_name": "Studio", "ma_base_url": "https://example.com", "entry_agent_id": "root",
                  "replay_enabled": False}
        async def save(revision):
            return await ma.save(conn, tenant_id="default", connection_id="studio", expected_revision=revision,
                                 config=config, actor="admin")
        await save(0)
        detail = {"session_ids": ["session"], "execution_provenance": [{"connection_id": "studio"}]}
        await conn.execute(f"UPDATE {pg_env.schema}.skill_candidates SET detail=$2::jsonb WHERE candidate_id=$1",
                           cid, json.dumps(detail))
        repo = CandidateRepository(pg_env.tx)
        async def blockers():
            row = await repo.require(conn, cid)
            disabled = await disabled_replay_connections(services, conn)
            return (await candidate_payload(conn, pg_env.tx, row, disabled_replay=disabled))["replay_blockers"]
        assert await blockers() == [{"connection_id": "studio", "name": "Studio"}]
        with pytest.raises(CandidateStateError, match="未开启 MA 回放：Studio"):
            await submit_validation(conn, services, tenant_id="default", candidate_id=cid, command_id="no-run",
                                    config=await load_skills_config(ConfigRepository(pg_env.tx), conn),
                                    actor="admin", revision=1)
        assert (await repo.require(conn, cid))["status"] == "open"
        assert not await conn.fetchval(f"SELECT 1 FROM {pg_env.schema}.worker_tasks WHERE task_id='no-run'")
        config["replay_enabled"] = True
        await save(1)
        assert await blockers() == []
    _run(pg_env, "default", check)
