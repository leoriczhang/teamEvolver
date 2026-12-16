"""Report observed A/B quality separately from the release policy."""

from .metrics import metric_number


def _result(winner, basis, **details):
    return {"winner": winner, "basis": basis, **details}


def _ma_pair_problem(baseline, candidate, materials):
    a, b = (side.get("execution_snapshot") or {} for side in (baseline, candidate))
    if not a.get("session_id") or not b.get("session_id") or a["session_id"] == b["session_id"]:
        return "isolated_sessions_unverified"
    for key in ("environment_id", "environment_config_sha256", "agent_id", "agent_version",
                "agent_execution_config_sha256"):
        if not a.get(key) or a[key] != b.get(key):
            return "execution_target_unverified"
    for key in ("runtime_tree_sha256", "runtime_ready_verified", "vault_ids"):
        if a.get(key) != b.get(key):
            return "execution_target_differs"
    if a.get("runtime_tree_sha256") and a.get("runtime_ready_verified") is not True:
        return "runtime_readiness_unverified"
    if any(not isinstance(side.get("materials"), list) for side in (a, b)):
        return "material_readback_unavailable"
    def identity(items):
        return {m.get("path"): (m.get("sha256"), m.get("size")) for m in items}

    expected = identity(materials)
    if (any(identity(side["materials"]) != expected for side in (a, b))
            or any(not path or not sha or size is None for path, (sha, size) in expected.items())):
        return "material_readback_differs"
    return None


def compare_replay_pair(results, checklists, efficiency, *, runtime_type, method, materials=(), subject_kind="skill"):
    if method != "full_ab":
        return _result("inconclusive", "baseline_not_run")
    baseline, candidate = (results.get(branch) or {} for branch in ("baseline", "candidate"))
    if any(not side.get("ok") for side in (baseline, candidate)):
        return _result("inconclusive", "execution_incomplete")
    states = {side.get("status") for side in (baseline, candidate)}
    if "external_blocked" in states:
        return _result("inconclusive", "execution_externally_blocked")
    if "assessment_pending" in states:
        return _result("inconclusive", "assessment_pending")
    if not states <= {"completed", "checklist_incomplete"}:
        return _result("inconclusive", "execution_incomplete")
    for key in ("execution_manifest_hash", "context_input_hash"):
        # Memory replay changes the context snapshot by design.
        if key == "context_input_hash" and subject_kind == "memory":
            continue
        if not baseline.get(key) or baseline[key] != candidate.get(key):
            return _result("inconclusive", "inputs_unverified")
    if runtime_type == "managed-agents":
        problem = _ma_pair_problem(baseline, candidate, materials)
        if problem:
            return _result("inconclusive", problem)
    counts = {}
    for branch in ("baseline", "candidate"):
        report = checklists[branch]
        if (report.get("judge") in {None, "", "not_run", "unavailable"}
                or report.get("external_blocked") or report.get("unassessed_count") or not report.get("total")):
            return _result("inconclusive", "checklist_evidence_unavailable")
        counts[branch] = {key: report[key] for key in ("satisfied_count", "total", "unmet_ids")}
    passed = {branch for branch in counts if checklists[branch]["all_satisfied"]}
    if not passed:
        return _result("inconclusive", "neither_completed_checklist", checks=counts)
    if len(passed) == 1:
        return _result(passed.pop(), "checklist_completion", checks=counts)
    metrics = ("interaction_turns", "tool_call_count", "total_tokens")
    if any(metric_number(efficiency[branch].get(key)) is None for branch in counts for key in metrics):
        return _result("inconclusive", "efficiency_evidence_unavailable", checks=counts)
    winners = [efficiency["dimensions"][key]["winner"] for key in metrics]
    if winners[0] in {"baseline", "candidate"}:
        return _result(winners[0], "interaction_turns", checks=counts)
    secondary = set(winners[1:]) - {"tie"}
    if len(secondary) == 1:
        return _result(secondary.pop(), "tools_and_tokens", checks=counts)
    return _result("mixed" if secondary else "tie", "tools_and_tokens", checks=counts)


def summarize_comparisons(outputs):
    cases = [
        {"case_id": result.get("case_id") or name,
         **(result.get("comparison") or _result("inconclusive", "comparison_unavailable"))}
        for name, result in outputs
    ]
    winners = {case["winner"] for case in cases}
    if not winners or "inconclusive" in winners:
        return _result("inconclusive", "incomplete_case_evidence", cases=cases)
    decisive = winners - {"tie"}
    winner = "mixed" if len(decisive) > 1 else next(iter(decisive), "tie")
    return _result(winner, "case_comparisons", cases=cases)
