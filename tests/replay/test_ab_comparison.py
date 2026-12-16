from copy import deepcopy

import pytest

from team_replay.comparison import compare_replay_pair
from team_replay.metrics import compare_efficiency
from team_replay.repository import reusable_execution
from team_replay.runner import aggregate_results


@pytest.fixture
def pair():
    materials = [{"path": "shot.mp4", "size": 10, "sha256": "abc"}]
    side = {
        "status": "completed", "ok": True, "execution_manifest_hash": "manifest",
        "context_input_hash": "context", "interaction_turns": 1, "tool_call_count": 2, "total_tokens": 200,
        "execution_snapshot": {
            "session_id": "real-base", "agent_id": "agent", "agent_version": "2",
            "environment_id": "env", "environment_config_sha256": "same",
            "agent_execution_config_sha256": "same", "materials": materials,
        },
    }
    results = {"baseline": side, "candidate": deepcopy(side)}
    results["candidate"]["execution_snapshot"]["session_id"] = "real-candidate"
    report = {"judge": "model", "total": 2, "satisfied_count": 2,
              "unmet_ids": [], "all_satisfied": True}
    reports = {"baseline": report, "candidate": deepcopy(report)}
    return results, reports, materials


def compare(pair, method="full_ab"):
    results, reports, materials = pair
    metrics = compare_efficiency(results["baseline"], results["candidate"], checklists=reports)
    return compare_replay_pair(results, reports, metrics, runtime_type="managed-agents",
                               method=method, materials=materials)


def test_failed_and_single_branches_cannot_supply_a_winner(pair):
    assert compare(pair, "candidate_execution")["basis"] == "baseline_not_run"
    pair[0]["baseline"].update(ok=False, status="failed")
    assert compare(pair)["basis"] == "execution_incomplete"


@pytest.mark.parametrize(("status", "basis"), [
    ("assessment_pending", "assessment_pending"), ("external_blocked", "execution_externally_blocked"),
])
def test_inconclusive_evidence_distinguishes_assessment_from_an_external_block(pair, status, basis):
    pair[0]["baseline"]["status"] = status
    assert compare(pair) == {"winner": "inconclusive", "basis": basis}


def test_only_one_side_meeting_all_checks_can_win_after_executing_both_branches(pair):
    pair[0]["baseline"].update(status="checklist_incomplete")
    pair[1]["baseline"].update(all_satisfied=False, satisfied_count=1, unmet_ids=["C2"])
    assert compare(pair)["winner"] == "candidate"


def test_unassessed_checklist_cannot_turn_other_branch_completion_into_a_win(pair):
    pair[0]["candidate"].update(status="checklist_incomplete", total_tokens="unavailable")
    pair[1]["candidate"].update(all_satisfied=False, satisfied_count=1, unassessed_count=1)
    assert compare(pair)["basis"] == "checklist_evidence_unavailable"


def test_new_isolated_sessions_and_exact_materials_are_required(pair):
    a, b = (pair[0][branch]["execution_snapshot"] for branch in ("baseline", "candidate"))
    b["session_id"] = a["session_id"]
    assert compare(pair)["basis"] == "isolated_sessions_unverified"
    b["session_id"] = "real-candidate"
    b["materials"][0]["sha256"] = "different"
    assert compare(pair)["basis"] == "material_readback_differs"


def test_efficiency_distinguishes_winner_tie_and_unavailable_metrics(pair):
    assert compare(pair)["winner"] == "tie"
    pair[0]["candidate"].update(total_tokens=210, tool_call_count=3)
    assert compare(pair)["winner"] == "baseline"
    pair[0]["candidate"].update(tool_call_count=1)
    assert compare(pair)["winner"] == "mixed"
    pair[0]["candidate"].update(total_tokens="unavailable")
    assert compare(pair)["basis"] == "efficiency_evidence_unavailable"


def test_case_failure_does_not_become_an_overall_baseline_win():
    result = aggregate_results([
        ("first", {"status": "evaluated", "verdict": "reject",
                   "case_id": "first", "comparison": {"winner": "baseline", "basis": "interaction_turns"}}),
        ("second", {"status": "failed", "verdict": "inconclusive", "case_id": "second"}),
    ])
    assert result["verdict"] == "inconclusive"
    assert result["comparison"]["winner"] == "inconclusive"
    assert result["comparison"]["cases"][0]["winner"] == "baseline"


def test_full_ab_reuses_pending_baseline_assessment_but_recovers_failed_execution(pair):
    branches = pair[0]
    branches["baseline"]["status"] = "assessment_pending"
    branches["candidate"]["status"] = "checklist_incomplete"
    assert reusable_execution({"cases": [branches]}, full_ab=True)
    branches["baseline"].update(status="failed", ok=False)
    branches["candidate"].update(status="completed", completed=True,
                                 checklist_report={"judge": "model", "all_satisfied": True})
    assert not reusable_execution({"cases": [branches]}, full_ab=True)
    assert reusable_execution({"cases": [branches]}, full_ab=False)
