"""A full Checklist is required on both sides before efficiency comparison."""

import pytest

from team_replay.execution import run_branch
from team_replay.hooks import AgentObservation, ReplayContext, ReplayTreatment
from team_replay.metrics import compare_efficiency
from team_replay.policy import aggregate_case_checklists, progressive_replay_decision


def test_candidate_cannot_win_against_an_unfinished_baseline():
    efficiency = compare_efficiency(
        {"interaction_turns": 8, "total_tokens": 100},
        {"interaction_turns": 2, "total_tokens": 20},
    )
    policy = progressive_replay_decision(
        efficiency=efficiency,
        baseline_checklist={"judge": "model", "total": 2, "all_satisfied": False},
        candidate_checklist={"judge": "model", "total": 2, "all_satisfied": True},
    )
    assert policy["verdict"] == "inconclusive"
    assert not policy["accepted"] and policy["decisive_metrics"] == []
    assert policy["metric_changes"] == {}


def test_branch_continues_for_every_unmet_item_despite_claimed_completion():
    sent, closed = [], []

    class Session:
        def send(self, message):
            sent.append(message)
            return AgentObservation("Working", metrics={"tool_call_count": 1, "total_tokens": 10})

        def close(self):
            closed.append(True)

    class Factory:
        def open(self, context):
            return Session()

    def judge(**kwargs):
        done = int((kwargs["harness"].get("previous_checklist_report") or {}).get("rounds", 0)) + 1 >= 9
        return {"judge": "model", "all_satisfied": True, "items": [
            {"id": "R1", "satisfied": done, "status": "passed" if done else "failed",
             "evidence": "actual output" if done else "Agent reports rendering is still in progress"},
        ]}

    context = ReplayContext(
        request_id="full", runtime_type="fake", treatment=ReplayTreatment("baseline", None),
        materials=(), context_snapshot={}, timeout_seconds=30, source_session={},
    )
    result = run_branch(
        Factory(), context,
        {"query": "Complete the video", "checks": [{"id": "R1", "kind": "output", "text": "Render the video"}]},
        harness={}, max_interactions=20, judge=judge, feedback=lambda **kw: "Please finish rendering",
    )
    assert result["completed"] and result["interaction_turns"] == 9
    assert result["total_tokens"] == 90 and result["tool_call_count"] == 9
    assert len(sent) == 9 and len(closed) == 1


def test_final_delivery_continues_past_twenty_rounds_and_requests_missing_evidence():
    sent = []
    selected = []

    class Session:
        def send(self, message):
            sent.append(message)
            return AgentObservation(
                f"Delivery {len(sent)}", messages=[{"role": "assistant", "content": "Not final evidence"}]
            )

        def close(self):
            pass

    def judge(**kwargs):
        assert kwargs["messages"] == []
        assert kwargs["interactions"][0]["response"] == f"Delivery {len(sent)}"
        if len(sent) == 1:
            status, evidence = "unassessed", "The delivered file could not be opened"
        elif len(sent) < 22:
            status, evidence = "failed", "The submitted video is missing captions"
        else:
            status, evidence = "passed", "The submitted video has readable captions"
        return {"judge": "model", "items": [{"id": "R1", "satisfied": status == "passed",
                                             "status": status, "evidence": evidence}]}

    def feedback(**kwargs):
        [item] = kwargs["selected_items"]
        selected.append(item)
        return ("请重新附上可以打开的成片。" if item.get("request_evidence") else "请补上字幕再交付。")

    context = ReplayContext(
        request_id="final", runtime_type="fake", treatment=ReplayTreatment("candidate", None),
        materials=(), context_snapshot={}, timeout_seconds=30, source_session={},
    )
    case = {
        "query": "Make a two-minute video with captions.",
        "checks": [{"id": "R1", "kind": "output", "text": "The delivered video includes captions."}],
        "provenance": {"evaluation_scope": "final_delivery"},
        "validation_method": "candidate_execution",
    }
    from team_replay.config import run_options

    limit = run_options({})["max_interactions"]
    result = run_branch(None, context, case, harness={}, max_interactions=limit,
                        judge=judge, feedback=feedback, session=Session())
    assert result["completed"] and result["interaction_turns"] == 22
    assert sent[:3] == [case["query"], "请重新附上可以打开的成片。", "请补上字幕再交付。"]
    assert selected[0]["request_evidence"] and "request_evidence" not in selected[1]
    assert result["stop_reason"] == "checklist_satisfied"


@pytest.mark.parametrize("incomplete", ["baseline", "candidate", "both"])
def test_partial_runs_keep_actual_metrics_without_computing_deltas(incomplete):
    reports = {
        branch: {"judge": "model", "total": 2, "all_satisfied": incomplete not in (branch, "both")}
        for branch in ("baseline", "candidate")
    }
    efficiency = compare_efficiency(
        {"interaction_turns": 20, "total_tokens": 100},
        {"interaction_turns": 3, "total_tokens": 20}, checklists=reports,
    )
    assert efficiency["comparison_ready"] is False
    assert efficiency["baseline"]["interaction_turns"] == 20
    assert efficiency["candidate"]["total_tokens"] == 20
    assert all(d["delta"] is None and d["winner"] == "unavailable" for d in efficiency["dimensions"].values())
    assert progressive_replay_decision(
        efficiency=efficiency, baseline_checklist=reports["baseline"], candidate_checklist=reports["candidate"],
    )["verdict"] == "inconclusive"


def test_missing_case_report_cannot_disappear_from_aggregate_gate():
    result = aggregate_case_checklists([
        {"baseline": {"checklist_report": {"judge": "model", "items": [
            {"id": "R1", "satisfied": True, "evidence": "a rendered video"},
        ]}}},
        {"baseline": {}},
    ], branch="baseline")
    assert not result["all_satisfied"] and result["judge"] == "unavailable"
