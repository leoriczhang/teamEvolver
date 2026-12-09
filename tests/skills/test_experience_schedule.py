from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from team_skills.config import SkillsModuleConfig
from team_skills.evolution import schedule
from team_skills.evolution.repository import EvolutionRepository
from tests.support.postgres import _run


@pytest.mark.asyncio
@pytest.mark.parametrize(("mode", "evolution_mode", "expected"), [
    ("automatic", "manual", "enqueued"),
    ("manual", "automatic", "manual"),
    ("inherit", "automatic", "enqueued"),
])
async def test_experience_schedule_has_its_own_trigger_and_accepts_one_archive(
    monkeypatch, mode, evolution_mode, expected,
):
    @asynccontextmanager
    async def tenant_tx(tenant):
        yield object()

    services = SimpleNamespace(tx=SimpleNamespace(tenant_tx=tenant_tx), extras={"config_repo": None})
    config = SkillsModuleConfig(1, {"experience_trigger_mode": mode, "evolution_trigger_mode": evolution_mode,
                                    "min_group_sessions": 50, "min_group_users": 50})
    first = {"session_id": "s1", "content_hash": "v1", "connection_id": "ma-one"}
    other = {"session_id": "s2", "content_hash": "v2", "connection_id": "ma-two"}
    repo = SimpleNamespace(automatic_experience_status=AsyncMock(return_value=(False, None)),
                           pending_experience_sessions=AsyncMock(return_value=[first, other]))
    enqueue = AsyncMock(return_value=({"command_id": "experience:auto:job"}, True))
    monkeypatch.setattr(schedule, "load_skills_config", AsyncMock(return_value=config))
    monkeypatch.setattr(schedule, "lock_key", AsyncMock())
    monkeypatch.setattr(schedule, "EvolutionRepository", lambda tx: repo)
    monkeypatch.setattr(schedule, "enqueue_command", enqueue)
    result = await schedule.experience_tick(services, tenant_id="tenant")
    assert result["state"] == expected
    if expected == "enqueued":
        assert enqueue.await_args.kwargs["kind"] == "skill.experience"
        assert enqueue.await_args.kwargs["payload"]["source_policy"] == schedule.CURRENT_SKILL_POLICY
        assert enqueue.await_args.kwargs["payload"]["sources"] == [first]
        assert enqueue.await_args.kwargs["payload"]["connection_id"] == "ma-one"
    else:
        enqueue.assert_not_awaited()


@pytest.mark.postgres
def test_scheduler_prioritizes_business_time_and_retries_only_missed_skill(pg_env):
    repo = EvolutionRepository(pg_env.tx)

    async def verify(conn):
        await conn.execute(
            "INSERT INTO sessions(tenant_id,session_id,decision,content_ref,content_hash,business_time,ingested_at) "
            "VALUES ('default','old','valuable','archive','v1','2026-01-01','2026-03-01'),"
            "('default','short','skipped','archive','v1','2026-02-01','2026-02-01'),"
            "('default','opaque-skip','skipped','archive','v1','2026-02-01','2026-02-01'),"
            "('default','unanalyzed','','archive','v1','2026-02-01','2026-02-01'),"
            "('default','unknown-time','valuable','archive','v1',NULL,'2026-03-01')"
        )
        await conn.execute(
            """UPDATE sessions SET judge='{"source":"llm"}',filter_audit='{"mode":"merged"}'
               WHERE session_id='short'"""
        )
        await conn.execute(
            "INSERT INTO skill_commands(tenant_id,command_id,kind,request_hash,payload_hash,payload) VALUES "
            "('default','old-command','skill.experience','x','x','{}'),"
            "('default','backfill','skill.experience','x','x','{}')"
        )
        await repo.consume_experience_sessions(conn, tenant_id="default", command_id="old-command",
                                               sessions=[{"session_id": "old", "content_hash": "v1"}])
        for key, status in [("video-studio", "no_eligible_sessions"), ("sound", "merged_into_candidate")]:
            await repo.save_branch(conn, tenant_id="default", command_id="old-command", key=key,
                                   session_ids=["old"], result={"experience": {"status": status}})
        fresh, backfill = await repo.pending_experience_sessions(conn, limit=10)
        assert backfill["session_id"] == "old"
        assert backfill["experience_retry_skills"] == ["video-studio"]
        assert backfill["previous_experience_command"] == "old-command"
        assert fresh["session_id"] == "short"
        await repo.consume_experience_sessions(conn, tenant_id="default", command_id="backfill", sessions=[backfill])
        assert [x["session_id"] for x in await repo.pending_experience_sessions(conn, limit=10)] == ["short"]
        assert (await repo.branch(conn, "old-command", "sound"))["experience"]["status"] == "merged_into_candidate"

    _run(pg_env, "default", verify)
