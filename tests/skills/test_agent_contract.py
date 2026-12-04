import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from team_skills.evolution.agent import runner
from team_skills.evolution.agent.cards import build_session_index
from team_skills.evolution.agent.contract import parse_turn
from team_skills.evolution.agent.runner import run_skill_agent
from team_skills.evolution.agent.tools import ToolContext, _tool_read_session


def test_planner_checks_independent_sources_before_skipping_corroborated_method():
    first = {"type": "plan", "action_candidate": "skip", "rationale": "One task only"}
    second = {**first, "rationale": "Existing Rule 4 covers both", "methodology_reviews": [{
        "methodology_id": "m1", "reason": "Rule 4 already requires this camera framing",
        "evidence_session_ids": ["game", "puzzle"],
    }]}
    service = SimpleNamespace(chat=AsyncMock(side_effect=[json.dumps(first), json.dumps(second)]))
    decision = asyncio.run(run_skill_agent(
        service, stage="evolve_skill", system_prompt="review", max_rounds=2,
        sessions=[{"session_id": "game"}, {"session_id": "puzzle"}],
        evolution_context={"corroborated_methodologies": [{"methodology_id": "m1", "evidence": [
            {"session_id": "game", "quote": "behind the actor"}, {"session_id": "puzzle", "quote": "from behind"},
        ]}]},
    ))
    assert decision["rationale"] == second["rationale"]
    assert decision["methodology_reviews"] == second["methodology_reviews"]
    assert decision["agent_audit"][0]["type"] == "methodology_review_required"


def test_current_final_envelope_is_accepted() -> None:
    parsed = parse_turn('{"type":"final","decision":{"action":"skip","rationale":"done"}}')

    assert parsed["ok"] is True
    assert parsed["type"] == "final"
    assert parsed["decision"]["action"] == "skip"


def test_slow_planner_reserves_a_final_model_call(monkeypatch):
    async def check():
        plan = {"type": "plan", "action_candidate": "improve_skill",
                "evidence_classification": {"team_skill": [{"claim": "Camera framing"}]}}
        final = {"type": "final", "decision": {"action": "improve_skill",
                 "evidence_classification": plan["evidence_classification"], "skill": {"content": "New SOP"}}}
        calls = []

        async def chat(messages, **opts):
            calls.append((messages[-1]["content"], opts["total_timeout_seconds"]))
            if len(calls) == 1:
                return json.dumps(plan)
            if len(calls) == 2:
                await asyncio.Event().wait()
            return json.dumps(final)

        decision = await run_skill_agent(SimpleNamespace(chat=chat), stage="evolve_skill",
                                         skill_name="demo", system_prompt="review", planning_budget=0.09)
        assert decision["skill"]["content"] == "New SOP"
        assert [event["type"] for event in decision["agent_audit"]] == [
            "plan_accepted", "request_timeout", "deadline_submit", "final",
        ]
        assert 0 < calls[-1][1] < calls[0][1]

    asyncio.run(check())

def test_exhausted_planner_keeps_audit_instead_of_recording_an_evidence_skip():
    first = {"type": "final", "decision": {"action": "skip", "rationale": "one case"}}
    last = {"type": "tool_calls", "calls": [{"tool": "read_session"}]}
    service = SimpleNamespace(chat=AsyncMock(side_effect=[json.dumps(first), json.dumps(last)]))
    decision = asyncio.run(run_skill_agent(
        service, stage="evolve_skill", system_prompt="review", max_rounds=2,
        sessions=[{"session_id": "game"}, {"session_id": "puzzle"}],
        evolution_context={"corroborated_methodologies": [{"methodology_id": "m1", "evidence": [
            {"session_id": "game", "quote": "behind the actor"}, {"session_id": "puzzle", "quote": "from behind"},
        ]}]},
    ))
    assert decision["planner_incomplete"] is True
    assert [a["type"] for a in decision["agent_audit"]] == ["final_rejected", "final_turn_requires_decision"]
    assert "m1" in decision["agent_audit"][0]["errors"][0]


def test_compaction_preserves_accepted_plan_and_rejects_replanning(monkeypatch):
    plan = {"type": "plan", "action_candidate": "improve_skill",
            "evidence_classification": {"team_skill": [{"requirement": "camera framing"}]}}
    final = {"type": "final", "decision": {"action": "improve_skill",
             "evidence_classification": plan["evidence_classification"], "skill": {"content": "New SOP"}}}
    seen = []

    async def chat(messages, **_):
        seen.append(tuple(m["content"] for m in messages))
        return json.dumps([plan, plan, final][len(seen) - 1])

    monkeypatch.setattr(runner, "byte_size", lambda _: runner.MODEL_EVIDENCE_BYTES + 1)
    monkeypatch.setattr(runner, "bounded_evidence", AsyncMock(return_value="context summary"))
    decision = asyncio.run(run_skill_agent(SimpleNamespace(chat=chat), stage="evolve_skill",
                                          skill_name="demo", system_prompt="review", max_rounds=3))

    compacted = json.loads(seen[1][1])
    assert compacted["authoritative_loop_state"]["plan_action"] == "improve_skill"
    assert compacted["accepted_plan_evidence"]["team_skill"] == plan["evidence_classification"]["team_skill"]
    assert [a["type"] for a in decision["agent_audit"]] == ["plan_accepted", "duplicate_plan_rejected", "final"]
    assert decision["skill"]["content"] == "New SOP"


def test_legacy_one_shot_decision_is_rejected() -> None:
    parsed = parse_turn('{"action":"skip","rationale":"old shape"}')

    assert parsed == {"ok": False, "error": "unrecognized turn shape"}


def test_legacy_bare_merge_skill_is_rejected() -> None:
    parsed = parse_turn('{"name":"demo","content":"old shape"}')

    assert parsed == {"ok": False, "error": "unrecognized turn shape"}


def test_evolution_can_compare_user_requirements_without_loading_tool_logs() -> None:
    sessions = [
        {"session_id": "initial", "user_alias": "private-one", "_trajectory": "tool debug data", "turns": [
            {"turn_num": 3, "prompt_text": "先做一版草稿"},
            *[{"prompt_text": "补充信息" * 300} for _ in range(20)],
            {"turn_num": 24, "prompt_text": "验收前先确认引用可访问"},
        ]},
        {"session_id": "follow-up", "user_alias": "private-one"},
        {"session_id": "independent", "user_alias": "private-two"},
    ]
    index = build_session_index(sessions)
    assert "`initial` | user-1" in index and "`follow-up` | user-1" in index
    assert "`independent` | user-2" in index and "private-" not in index

    ctx = ToolContext(stage="evolve_skill", sessions=sessions)
    result = asyncio.run(_tool_read_session(ctx, {"session_id": "initial", "part": "user_turns"}))
    assert result["ok"] and result["truncated"]
    assert result["content"].startswith("Turn 3: 先做一版草稿")
    assert result["content"].endswith("Turn 24: 验收前先确认引用可访问")
    assert "tool debug data" not in result["content"]


def test_planner_indexes_large_source_contracts_without_preflight_compaction(monkeypatch):
    system = "source requirement " * 10_000
    session = {"session_id": "archive", "_source_contract": {
        "entry_agent_id": "director", "agents": [{"id": "director", "version": 2, "system": system}],
        "input_modalities": ["video"],
    }}
    compact = AsyncMock(side_effect=AssertionError("first round must not compress source text"))
    monkeypatch.setattr(runner, "bounded_evidence", compact)

    async def chat(messages, **_):
        card = messages[1]["content"]
        assert "archive" in card and "director" in card and "video" in card
        assert "source requirement" not in card
        return '{"type":"plan","action_candidate":"skip","rationale":"No new evidence"}'

    decision = asyncio.run(run_skill_agent(
        SimpleNamespace(chat=chat), stage="evolve_skill", system_prompt="review",
        sessions=[session], planning_budget=10,
    ))
    assert decision["action"] == "skip"
    ctx = ToolContext(stage="evolve_skill", sessions=[session], compact_source_contracts=True)
    details = asyncio.run(_tool_read_session(ctx, {"session_id": "archive", "part": "source_contract", "offset": 30}))
    assert details["content"] == system[30:10030]
    assert details["next_offset"] == 10030
