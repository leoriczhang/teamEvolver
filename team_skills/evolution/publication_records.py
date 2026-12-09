"""Publication facts, independent of the decision to admit a package."""
from team_replay.repository import ReplayRepository
from team_skills.candidates.repository import BASELINE_FUSION_ACTOR

_TE_ACTORS = {"evolution", "experience-distillation", BASELINE_FUSION_ACTOR}
_LEGACY_CONFIRMATION = "Operator selected force publication of this candidate revision"


def content_origin(item, events):
    detail = item["detail"]
    if detail.get("publication_origin") in {"human_authored", "imported"}:
        return detail["publication_origin"]
    if detail.get("user_modified") and detail.get("rationale") == "Changes staged by a workspace operator":
        return "human_authored"
    if (detail.get("user_modified") or any(
        e["kind"] == "revised" and e["actor"] not in _TE_ACTORS for e in events
    )):
        return "human_revised"
    return "te_original"


def checklist_outcome(checklist):
    if (not isinstance(checklist.get("total"), int) or checklist["total"] < 1
            or checklist.get("judge") in {"unavailable", "not_run"}
            or checklist.get("external_blocked") or checklist.get("unassessed_count")):
        return "inconclusive"
    if checklist.get("all_satisfied") is True:
        return "passed"
    if (type(checklist.get("unmet_count")) is int and checklist["unmet_count"] > 0) or (
        checklist.get("all_satisfied") is False and type(checklist.get("satisfied_count")) is int
        and checklist["satisfied_count"] < checklist["total"]
    ):
        return "failed"
    return "inconclusive"


def record(item, events, rows, *, actor="", confirmed=False, reason="", legacy=False, current_run=""):
    """Use candidate Checklist facts; never infer them from a publish or A/B verdict."""
    evaluation = item.get("evaluation") or {}
    if evaluation.get("candidate_revision") != item["revision"]:
        evaluation = {}
    replay = evaluation.get("replay") or {}
    current_replay = current_run and replay.get("validation_method") in {"full_ab", "candidate_execution"}
    runs = [{
        "run_id": row["run_id"],
        "status": row["status"],
        "outcome": (checklist_outcome(row["checklist"])
                    if row["status"] == "evaluated" and not row.get("blocked") else "inconclusive"),
    } for row in rows if not (current_replay and row["run_id"] == current_run and row["status"] == "unfinished")]
    if current_replay and not any(run["run_id"] == current_run for run in runs):
        runs.append({"run_id": current_run, "status": replay.get("status") or evaluation.get("status"),
                     "outcome": checklist_outcome((replay.get("checklist") or {}).get("candidate") or {})})
    passed = sum(run["outcome"] == "passed" for run in runs)
    failed = sum(run["outcome"] == "failed" for run in runs)
    if runs:
        verification = ("passed" if passed and not failed else "partial" if passed
                        else "failed" if failed else "inconclusive")
    elif ((evaluation.get("validation_method") or replay.get("validation_method")) == "experience_only"
            and (evaluation.get("static_validation") or {}).get("passed") is True):
        verification = "experience_checked"
    elif (legacy or evaluation) and not replay:
        verification = "unrecorded" if legacy else "not_run"
    else:
        verification = "inconclusive" if replay and replay.get("status") != "not_required" else (
            "unrecorded" if legacy else "not_run"
        )
    return {
        "origin": content_origin(item, events),
        "trigger": "automatic" if actor == "evolution" else "manual" if actor or confirmed else "unknown",
        "actor": actor,
        "approval": "confirmed" if confirmed else "validated",
        "verification": verification,
        "passed": passed, "failed": failed, "total": passed + failed, "runs": runs,
        "candidate_revision": item["revision"], "tree_sha256": item["tree_sha256"],
        **({"reason": reason} if reason and reason != _LEGACY_CONFIRMATION else {}),
    }


async def candidate_publication(conn, tx, item, events, *, actor="", confirmed=False, reason="",
                                current_run="", historical=False):
    decision = item.get("decision") or {}
    if historical:
        if decision.get("publication"):
            return decision["publication"]
        actor = next((e["actor"] for e in reversed(events) if e["to_status"] == "published"), "")
        confirmed = decision.get("mode") in {"force", "confirm"}
        reason = decision.get("operator_decision", "")
        if not confirmed:
            current_run = item.get("validate_task_id", "")
    cutoff = item.get("decided_at") if historical else await conn.fetchval("SELECT clock_timestamp()")
    rows = await ReplayRepository(tx).publication_evidence(
        conn, name=item["skill_name"], candidate_id=item["candidate_id"], revision=item["revision"],
        tree=item["tree_sha256"], cutoff=cutoff,
    )
    return record(item, events, rows, actor=actor, confirmed=confirmed, reason=reason,
                  legacy=historical, current_run=current_run)
