"""Replay configuration reaches adapters without introducing a hidden deadline."""
import pytest

from team_replay.config import run_options
from team_replay.engine import make_context
from team_replay.execution import run_branch
from team_replay.hooks import AgentObservation


@pytest.mark.parametrize("options,expected", [
    ({}, 0), ({"timeout_seconds": 0}, 0), ({"timeout_seconds": 1}, 1), ({"timeout_seconds": 30}, 30),
    ({"timeout_seconds": 600}, 600), ({"timeout_seconds": 7200}, 7200),
])
def test_deadline_options_reach_adapter_context(options, expected):
    timeout = run_options(options)["timeout_seconds"]
    context = make_context("baseline", None, {}, {"runtime": {"type": "managed-agents"}}, timeout)
    assert context.timeout_seconds == expected


@pytest.mark.parametrize("value", [-1, 2**53, True, None, 30.5, "0"])
def test_invalid_execution_deadlines_are_rejected(value):
    with pytest.raises(ValueError, match="timeout_seconds"):
        run_options({"timeout_seconds": value})


@pytest.mark.parametrize("native_error,service_recovers,turn_limit,expected_status,expected_turns", [
    (True, True, 3, "completed", 2),
    (True, False, 3, "external_blocked", 2),
    (False, False, 3, "external_blocked", 1),
    (True, False, 1, "external_blocked", 1),
])
def test_replay_recovers_once_in_same_session_on_native_tool_service_failure(
    native_error, service_recovers, turn_limit, expected_status, expected_turns,
):
    prompts = []
    closed = []
    case = {"query": "Deliver the video", "checks": [{"id": "R1", "kind": "output", "text": "Verify video"}]}

    class Session:
        def send(self, message):
            prompts.append(message)
            recovered = len(prompts) > 1 and service_recovers
            evidence = {
                "role": "tool" if native_error else "assistant", "has_error": True,
                "tool_call_id": "bash-call", "tool_name": "Bash", "event_id": "native-failure",
                "content": "task service unavailable: Tool execution failed due to a runtime issue.",
            }
            return AgentObservation("verified" if recovered else "blocked", messages=() if recovered else (evidence,))

        def close(self):
            closed.append(True)

    def judge(interactions, **_):
        passed = interactions[-1]["response"] == "verified"
        return {"judge": "model", "external_blocked": not passed,
                "items": [{"id": "R1", "satisfied": passed, "evidence": interactions[-1]["response"]}]}

    ctx = make_context("baseline", None, {}, {"runtime": {"type": "managed-agents"}}, 30)
    result = run_branch(None, ctx, case, harness={}, max_interactions=turn_limit, judge=judge, session=Session())
    assert (result["status"], result["interaction_turns"]) == (expected_status, expected_turns)
    assert prompts[0] == case["query"] and closed == [True]
    if expected_turns == 2:
        assert "沿用当前会话" in prompts[1]
        assert result["service_recovery"] == {"after_turn": 1, "tool_event_ids": ["native-failure"]}
        assert result["interactions"][0]["checklist_report"]["external_blocked"]
    else:
        assert "service_recovery" not in result
