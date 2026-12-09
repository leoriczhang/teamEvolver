"""A frozen cycle uses identical counts for admission and model instructions."""

from unittest.mock import AsyncMock

import pytest

from team_skills.evolution.session_processing import evidence_counts, evidence_gap
from team_skills.evolution.stages.execute import create_skill_from_sessions, evolve_skill_from_sessions
from team_skills.prompt_studio.catalog import get_prompt
from team_skills.prompt_studio.context import prompt_context


@pytest.mark.asyncio
@pytest.mark.parametrize("minimum", [1, 3])
async def test_cycle_admission_and_actual_model_messages_follow_tenant_thresholds(monkeypatch, minimum):
    runner = AsyncMock()
    monkeypatch.setattr("team_skills.evolution.agent.runner.run_skill_agent", runner)
    config = {
        "min_group_sessions": minimum, "min_group_users": minimum,
        "prompt_overrides": {"create_skill": "租户自定义：__MIN_GROUP_SESSIONS__ 个会话、__MIN_GROUP_USERS__ 位用户"},
    }
    first = [{"session_id": "one", "user_alias": "alice"}]
    enough = [*first, {"session_id": "two", "user_alias": "bob"}, {"session_id": "three", "user_alias": "carol"}]
    same_user = [{**s, "user_alias": "alice"} for s in enough]
    assert (evidence_gap(first, config) == "") is (minimum == 1)
    assert (evidence_gap(same_user, config) == "") is (minimum == 1)
    assert evidence_gap(enough, config) == ""
    assert evidence_counts(same_user, config) == {
        "sessions": 3, "users": 1, "min_sessions": minimum, "min_users": minimum,
    }

    with prompt_context(config):
        await evolve_skill_from_sessions(None, "demo", enough, None, [], bundle_contract={})
        await create_skill_from_sessions(None, enough, [])
    for stage, call in zip(("evolve_skill", "create_skill"), runner.await_args_list, strict=True):
        rendered = call.kwargs["system_prompt"]
        assert rendered == get_prompt(stage, config=config)["expanded_prompt"]
        assert f"最少独立会话数：{minimum}" in rendered
        assert f"最少不同用户数：{minimum}" in rendered
        assert "至少两个不同用户" not in rendered
    assert f"租户自定义：{minimum} 个会话、{minimum} 位用户" in runner.await_args.kwargs["system_prompt"]
