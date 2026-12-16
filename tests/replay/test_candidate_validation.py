"""Candidate Replay must run every Case and retain progress across attempts."""
import asyncio
import copy
import threading
from types import SimpleNamespace

import pytest

from team_skills.evolution.validation import TrueReplayValidator
from tests.support.replay import document


def job():
    cases = []
    for number in range(3):
        case = copy.deepcopy(document()["cases"][0])
        case["case_id"] = f"case-{number}"
        cases.append(case)
    return {
        "job_id": "candidate", "skill_name": "demo", "candidate_skill": {"name": "demo"},
        "replay_cases": cases,
    }


def outcome(case_id):
    return {
        "status": "evaluated", "case_id": case_id, "case_count": 1,
        "runtime_type": "fake", "verdict": "accept",
        "cases": [{
            branch: {
                "ok": True, "completed": True,
                "checklist_report": {
                    "judge": "model", "all_satisfied": True, "items": [{"id": "R1", "satisfied": True}],
                },
            } for branch in ("baseline", "candidate")
        }],
        "efficiency": {
            "baseline": {"interaction_turns": 1, "tool_call_count": 2, "total_tokens": 20},
            "candidate": {"interaction_turns": 1, "tool_call_count": 1, "total_tokens": 10},
        },
    }


@pytest.mark.asyncio
async def test_checkpoint_resume_skips_completed_case_and_continues_after_exception():
    calls, checkpoints = [], []

    def evaluate(spec, *, case_index, **options):
        calls.append(case_index)
        if case_index == 1:
            raise TimeoutError("Agent timeout")
        return outcome(spec.cases[case_index]["case_id"])

    async def checkpoint(case, result):
        checkpoints.append((case["case_id"], result))

    validator = TrueReplayValidator(SimpleNamespace(evaluate=evaluate))
    result = await validator(
        job(), {"concurrency": 1},
        cached={"case-0": outcome("case-0")}, on_case=checkpoint,
    )
    assert calls == [1, 2]
    assert [item[0] for item in checkpoints] == ["case-1", "case-2"]
    assert checkpoints[0][1]["reason"] == "TimeoutError: Agent timeout"
    assert result["completed"] == 3 and result["total"] == 3
    assert result["failed"] == 1 and result["verdict"] == "inconclusive"


@pytest.mark.asyncio
async def test_failed_preparation_preserves_other_case_runs_without_an_overall_winner():
    executed = []

    def evaluate(spec, *, case_index, **_):
        ident = spec.cases[case_index]["case_id"]
        executed.append(ident)
        return {**outcome(ident), "comparison": {"winner": "candidate", "basis": "interaction_turns"}}

    request = {**job(), "ma_errors": {"case-1": "Recorded materials unavailable"}}
    result = await TrueReplayValidator(SimpleNamespace(evaluate=evaluate))(request, {"concurrency": 1})
    assert executed == ["case-0", "case-2"]
    assert result["ab_completed"] == 2
    assert result["comparison"]["winner"] == "inconclusive"
    assert [case["winner"] for case in result["comparison"]["cases"]] == [
        "candidate", "inconclusive", "candidate",
    ]


@pytest.mark.asyncio
async def test_cases_execute_with_configured_bounded_concurrency():
    active, peak = 0, 0
    observed_options = []
    lock, release = threading.Lock(), threading.Event()

    def evaluate(spec, *, case_index, **options):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
            observed_options.append(options)
        assert release.wait(timeout=5), "Timed out waiting to release the in-flight Cases"
        with lock:
            active -= 1
        return outcome(spec.cases[case_index]["case_id"])

    validator = TrueReplayValidator(SimpleNamespace(evaluate=evaluate))
    work = asyncio.create_task(validator(job(), {"concurrency": 2, "timeout_seconds": 900, "max_interactions": 5}))
    try:
        async with asyncio.timeout(4):
            while len(observed_options) < 2:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.02)
    finally:
        release.set()
        result = await work
    assert peak == 2
    assert result["completed"] == 3 and result["succeeded"] == 3
    assert all(options["timeout_seconds"] == 900 for options in observed_options)
    assert all(options["max_interactions"] == 5 for options in observed_options)


@pytest.mark.asyncio
@pytest.mark.parametrize("config,override,expected", [
    ({}, None, 0), ({"timeout_seconds": 0}, None, 0),
    ({"timeout_seconds": 7200}, None, 7200), ({"timeout_seconds": 600}, 0, 0),
])
async def test_execution_deadline_preserves_unlimited_and_long_explicit_limits(config, override, expected):
    observed = []

    def evaluate(spec, *, case_index, **options):
        observed.append(options["timeout_seconds"])
        return outcome(spec.cases[case_index]["case_id"])

    request = job()
    if override is not None:
        request["execution_timeout_seconds"] = override
    result = await TrueReplayValidator(SimpleNamespace(evaluate=evaluate))(request, config)
    assert result["succeeded"] == 3
    assert observed == [expected] * 3


@pytest.mark.asyncio
async def test_stopped_validation_does_not_run_the_cases_queued_behind_it():
    from teamEvolver.runtime.repository import TaskCancelled

    calls = []

    def evaluate(spec, *, case_index, **options):
        calls.append(case_index)
        if case_index == 0:
            raise TaskCancelled("Worker task cancellation requested")
        return outcome(spec.cases[case_index]["case_id"])

    with pytest.raises(TaskCancelled):
        await TrueReplayValidator(SimpleNamespace(evaluate=evaluate))(job(), {"concurrency": 1})
    assert calls == [0]
