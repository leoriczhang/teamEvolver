"""Shared progressive-disclosure and checklist decision protocol."""

from __future__ import annotations

from typing import Any, Mapping

from .metrics import objective_replay_decision

DISCLOSURE_POLICY = "adaptive_judge_v1"


def assessment_pending(result):
    def pending(side):
        return isinstance(side, Mapping) and (
            side.get("status") == "assessment_pending"
            or bool((side.get("checklist_report") or {}).get("unassessed_count"))
        )

    return pending(result) or any(pending(pair.get(branch)) for pair in result.get("cases") or []
                                  if isinstance(pair, Mapping) for branch in ("baseline", "candidate"))


def normalize_case_checklist(case: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw_checks = case.get("checks") or []
    return [
        {
            "id": str(item.get("id") or ""),
            "text": str(item.get("text") or "").strip(),
            "kind": str(item.get("kind") or ""),
            **({"polarity": "must_not"} if item.get("polarity") == "must_not" else {}),
            **({"evidence_mode": item["evidence_mode"]} if item.get("evidence_mode") else {}),
        }
        for item in raw_checks
        if isinstance(item, Mapping)
        and str(item.get("id") or "").strip()
        and str(item.get("text") or "").strip()
        and item.get("kind") in {"output", "trajectory"}
    ]


def progressive_config(case: Mapping[str, Any]) -> dict[str, Any]:
    replay = case.get("replay") if isinstance(case.get("replay"), Mapping) else {}
    raw = replay.get("progressive_disclosure") if isinstance(replay.get("progressive_disclosure"), Mapping) else {}
    return {
        "enabled": bool(raw.get("enabled", True)),
        "initial_visibility": "query_only",
        "selection": DISCLOSURE_POLICY,
        "stop_when": "all_checklist_items_satisfied",
    }


def initial_query(case: Mapping[str, Any]) -> str:
    return str(case.get("query") or "").strip()


def select_replay_cases(
    cases: list[Any],
) -> list[tuple[str, int]]:
    """Run every canonical Dataset case."""
    selected: list[tuple[str, int]] = []
    for index, case in enumerate(cases):
        if not isinstance(case, Mapping):
            continue
        provenance = case.get("provenance") if isinstance(case.get("provenance"), Mapping) else {}
        window = str(provenance.get("evidence_window") or "recent")
        case_id = str(case.get("case_id") or index)
        selected.append((f"{window}:{case_id}", index))
    return selected


def normalize_checklist_report(
    branch: Mapping[str, Any],
    *,
    expected_checklist: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    raw = (
        branch.get("checklist_report")
        if isinstance(branch.get("checklist_report"), Mapping)
        else {}
    )
    expected = expected_checklist or []
    raw_items = raw.get("items") if isinstance(raw.get("items"), list) else []
    def verdict(actual):
        evidence = str(actual.get("evidence") or "")
        status = actual.get("status")
        if not evidence.strip() or status == "unassessed":
            status = "unassessed"
        elif status not in {"passed", "failed"}:
            status = "passed" if actual.get("satisfied") is True else "failed"
        return {"satisfied": status == "passed", "status": status, "evidence": evidence}

    by_id = {
        str(item.get("id") or ""): item
        for item in raw_items
        if isinstance(item, Mapping) and item.get("id")
    }
    items: list[dict[str, Any]] = []
    if expected:
        for expected_item in expected:
            item_id = str(expected_item.get("id") or "")
            actual = by_id.get(item_id, {})
            items.append(
                {
                    **expected_item,
                    **verdict(actual),
                }
            )
    else:
        items = [
            {
                "id": str(item.get("id") or ""),
                "text": str(item.get("text") or ""),
                "kind": str(item.get("kind") or "output"),
                **verdict(item),
            }
            for item in raw_items
            if isinstance(item, Mapping)
        ]
    satisfied = [item for item in items if item.get("satisfied")]
    unmet = [item for item in items if item["status"] == "failed"]
    unassessed = [item for item in items if item["status"] == "unassessed"]
    total = len(items)
    all_satisfied = bool(raw.get("all_satisfied")) if not items else not (unmet or unassessed)
    if total == 0:
        all_satisfied = True
    return {
        "all_satisfied": all_satisfied,
        "total": total,
        "satisfied_count": len(satisfied),
        "unmet_count": len(unmet),
        "unassessed_count": len(unassessed),
        "items": items,
        "satisfied_ids": [str(item.get("id") or "") for item in satisfied],
        "unmet_ids": [str(item.get("id") or "") for item in unmet],
        "unassessed_ids": [str(item.get("id") or "") for item in unassessed],
        "rounds": int(
            raw.get("rounds")
            or branch.get("interaction_turns")
            or len(branch.get("interactions") or [])
            or 0
        ),
        "judge": raw.get("judge", branch.get("judge", "")),
        "positive_observations": [
            value for value in raw.get("positive_observations") or []
            if isinstance(value, str) and value.strip()
        ],
        **{key: raw[key] for key in ("external_blocked", "blocking_conditions", "rule_violations", "error",
                                     "media_evidence")
           if key in raw},
    }


def aggregate_case_checklists(
    cases: list[dict[str, Any]],
    *,
    branch: str,
) -> dict[str, Any]:
    reports: list[dict[str, Any]] = []
    for case in cases:
        if not isinstance(case, Mapping):
            continue
        side = case.get(branch) if isinstance(case.get(branch), Mapping) else {}
        report = normalize_checklist_report(side)
        if report["total"] == 0:
            report.update(all_satisfied=False, judge="unavailable")
        reports.append(report)
    return {
        "all_satisfied": all(
            report.get("all_satisfied") for report in reports
        ) if reports else True,
        "case_count": len(reports),
        "total": sum(int(report.get("total") or 0) for report in reports),
        "satisfied_count": sum(
            int(report.get("satisfied_count") or 0) for report in reports
        ),
        "unmet_count": sum(
            int(report.get("unmet_count") or 0) for report in reports
        ),
        "unassessed_count": sum(report["unassessed_count"] for report in reports),
        "reports": reports,
        "judge": "unavailable" if any(report.get("judge") == "unavailable" for report in reports) else "model",
    }


def progressive_replay_decision(
    *,
    efficiency: Mapping[str, Any],
    baseline_checklist: Mapping[str, Any] | None = None,
    candidate_checklist: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare efficiency only after both complete, evidenced Checklists pass."""
    baseline = dict(baseline_checklist or {})
    candidate = dict(candidate_checklist or {})
    candidate_has_checklist = int(candidate.get("total") or 0) > 0
    baseline_has_checklist = int(baseline.get("total") or 0) > 0
    candidate_passed = candidate_has_checklist and candidate.get("all_satisfied") is True
    baseline_passed = baseline_has_checklist and baseline.get("all_satisfied") is True
    blocked = ""
    if baseline.get("judge") == "unavailable" or candidate.get("judge") == "unavailable":
        blocked = "checklist_judge_unavailable"
    elif baseline.get("unassessed_count") or candidate.get("unassessed_count"):
        blocked = "checklist_evidence_unavailable"
    elif not candidate_has_checklist or not baseline_has_checklist:
        blocked = "checklist_missing"
    elif not candidate_passed and not baseline_passed:
        blocked = "both_checklists_incomplete"
    elif not candidate_passed:
        blocked = "candidate_checklist_incomplete"
    elif not baseline_passed:
        blocked = "baseline_checklist_incomplete"
    if blocked:
        policy = {
            "accepted": False, "verdict": "inconclusive", "no_regression": False,
            "decision_basis": blocked, "primary_metric": "interaction_turns",
            "secondary_metrics": ["tool_call_count", "total_tokens"], "decisive_metrics": [],
            "metric_changes": {}, "improved_metrics": [], "regressed_metrics": [],
            "unchanged_metrics": [], "unavailable_metrics": [],
        }
    else:
        policy = objective_replay_decision(efficiency=dict(efficiency))
    policy["checklist"] = {
        "baseline": baseline,
        "candidate": candidate,
    }
    policy["policy"] = "progressive-checklist-then-turn-priority"
    return policy


def pending_disclosure_items(checklist, report):
    """The Judge may choose only checks that have not passed."""
    status = {
        str(item.get("id") or ""): item.get("status") or ("passed" if item.get("satisfied") else "failed")
        for item in report.get("items") or []
        if isinstance(item, Mapping)
    }
    return [dict(item, **({"request_evidence": True} if status[item["id"]] == "unassessed" else {}))
            for item in checklist if status.get(item["id"]) in {"failed", "unassessed"}]
