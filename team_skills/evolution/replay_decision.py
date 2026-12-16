"""Release evidence from the two frozen Candidate Validation datasets."""


TARGET_PIN_FIELDS = ("config_hash", "connection_revision", "runtime_hash", "binding_hash")


def case_evidence(case, result, *, target=None):
    selection = (case.get("provenance") or {}).get("replay_selection") or "current"
    evidence = {"case_id": case["case_id"], "selection": selection,
                "outcome": "unverified", "basis": "case_evidence_unavailable"}
    if target:
        actual = (result.get("target_validation") or {}).get(target["connection_id"]) or {}
        if any(actual.get(key) != target[key] for key in TARGET_PIN_FIELDS):
            return {**evidence, "basis": "case_target_pin_unverified"}
    comparison = result.get("comparison") or {}
    winner = comparison.get("winner")
    pairs = result.get("cases") or []
    if (result.get("status") != "evaluated" or len(pairs) != 1 or winner in {None, "inconclusive"}
            or result.get("baseline_mode") == "original_session" or comparison.get("observational")):
        return {**evidence, "basis": comparison.get("basis") or evidence["basis"]}

    pair = pairs[0]
    baseline, candidate = (pair.get(branch) or {} for branch in ("baseline", "candidate"))
    reports = [branch.get("checklist_report") or {} for branch in (baseline, candidate)]
    if any(report.get("judge") in {None, "", "not_run", "unavailable"} or not report.get("total")
           or report.get("unassessed_count") or report.get("external_blocked") for report in reports):
        return evidence
    if any(branch.get("ok") is not True for branch in (baseline, candidate)):
        return evidence
    if reports[1].get("rule_violations"):
        return {**evidence, "outcome": "regressed", "basis": "candidate_rule_violation"}
    if (winner == "baseline" and comparison.get("basis") == "checklist_completion"
            and candidate.get("status") == "checklist_incomplete"
            and candidate.get("stop_reason") == "interaction_limit"
            and baseline.get("completed") is True):
        return {**evidence, "outcome": "regressed", "basis": "candidate_checklist_incomplete_at_limit"}
    if not all(branch.get("completed") is True and report.get("all_satisfied") is True
               for branch, report in zip((baseline, candidate), reports, strict=True)):
        return {**evidence, "basis": "both_checklists_required"}

    verdict = result.get("verdict")
    if winner == "candidate" and verdict == "accept":
        outcome = "improved"
    elif winner in {"baseline", "mixed"} and verdict == "reject":
        outcome = "regressed"
    elif winner == "tie":
        outcome = "unchanged"
    else:
        return evidence
    return {**evidence, "outcome": outcome, "basis": result.get("reason") or comparison.get("basis")}


def apply_dataset_policy(summary, evidence, *, require_current):
    outcomes = {entry["outcome"] for entry in evidence}
    no_regression = bool(evidence) and not (outcomes & {"regressed", "unverified"})
    if "regressed" in outcomes:
        verdict, basis = "reject", "replay_case_regressed"
    elif not no_regression:
        verdict, basis = "inconclusive", "replay_case_evidence_unavailable"
    elif require_current and not any(e["selection"] == "current" and e["outcome"] == "improved" for e in evidence):
        verdict, basis = "inconclusive", "current_improvement_not_demonstrated"
    else:
        verdict = "accept"
        basis = "current_improved_no_regression" if require_current else "historical_no_regression"
    decision = {"verdict": verdict, "accepted": verdict == "accept", "no_regression": no_regression}
    summary.update(**decision, reason=basis, decision_policy={
        **summary.get("decision_policy", {}), **decision, "policy": "candidate-source-and-regression",
        "decision_basis": basis, "case_evidence": evidence,
    })


def gate_result(result, evidence):
    """Feed per-Case decisions to the existing runtime and pinned-target gates."""
    outcome = evidence["outcome"]
    verdict = {"improved": "accept", "unchanged": "accept", "regressed": "reject"}.get(outcome, "inconclusive")
    decision = {"verdict": verdict, "accepted": verdict == "accept"}
    return {**result, **decision, "target_validation": {
        ident: {**entry, **decision} for ident, entry in (result.get("target_validation") or {}).items()
    }}
