from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from team_skills.config import SkillsModuleConfig
from team_skills.evolution import schedule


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
        assert enqueue.await_args.kwargs["payload"]["sources"] == [first]
        assert enqueue.await_args.kwargs["payload"]["connection_id"] == "ma-one"
    else:
        enqueue.assert_not_awaited()
