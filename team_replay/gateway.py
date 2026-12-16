"""Small external Interface for optional Replay execution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .config import DEFAULT_REPLAY_CONFIG
from .contracts import (
    REPLAY_RUN_RESULT_SCHEMA,
    ReplaySpec,
    skill_job_from_spec,
)


def _subject(spec: ReplaySpec) -> dict[str, Any]:
    return {
        "kind": spec.subject_kind,
        **({"id": spec.subject_id} if spec.subject_id else {}),
        **({"ids": list(spec.subject_ids)} if spec.subject_ids else {}),
    }


@dataclass
class EmbeddedReplayGateway:
    """Adapter that runs the canonical engine in the current process."""

    evaluator: Callable[..., dict[str, Any]]

    def evaluate(
        self,
        spec: ReplaySpec,
        *,
        case_index: int | None = None,
        timeout_seconds: int = 0,
        max_interactions: int | None = None,
    ) -> dict[str, Any]:
        if spec.subject_kind not in {"skill", "skill_set"}:
            raise ValueError(
                "Embedded Skill gateway cannot materialize a Memory treatment"
            )
        interactions = int(max_interactions if max_interactions is not None else
                           spec.limits.get("max_interactions", DEFAULT_REPLAY_CONFIG["max_interactions"]))
        result = self.evaluator(
            spec.run_id,
            job=skill_job_from_spec(spec),
            case_index=case_index,
            timeout=max(0, int(timeout_seconds)),
            max_interactions=interactions,
        )
        return {
            "schema_version": REPLAY_RUN_RESULT_SCHEMA,
            "run_id": spec.run_id,
            "account_id": spec.account_id,
            "subject": _subject(spec),
            "policy": {"id": spec.policy_id},
            **result,
        }


class DisabledReplayGateway:
    """Adapter used when Replay is intentionally not enabled."""

    def __init__(self, reason: str = "Replay is disabled") -> None:
        self.reason = str(reason or "Replay is disabled")

    def evaluate(
        self,
        spec: ReplaySpec,
        *,
        case_index: int | None = None,
        timeout_seconds: int = 0,
        max_interactions: int | None = None,
    ) -> dict[str, Any]:
        del case_index, timeout_seconds, max_interactions
        return {
            "schema_version": REPLAY_RUN_RESULT_SCHEMA,
            "run_id": spec.run_id,
            "account_id": spec.account_id,
            "subject": _subject(spec),
            "policy": {"id": spec.policy_id},
            "status": "not_run",
            "accepted": False,
            "verdict": "inconclusive",
            "no_regression": False,
            "reason": self.reason,
            "cases": [],
        }


@dataclass
class HostReplayGateway:
    """Run the shared pure Engine through an explicitly injected ReplayHost."""
    host: object
    judge: Callable | None = None
    feedback: Callable | None = None

    async def historical_step(self, spec, case, *, run_id, state, save):
        from .historical import historical_step

        return await historical_step(
            spec, case, factory=self.host.resolve_replay_factory("managed-agents", {}),
            harness=self.host.judge_harness(), run_id=run_id, state=state,
            save=save, judge=self.judge, feedback=self.feedback,
        )

    def evaluate(self, spec, *, case_index=None, timeout_seconds=0, max_interactions=None):
        from dataclasses import replace

        from .runner import evaluate_spec

        pinned = replace(spec, limits={
            **spec.limits, "timeout_seconds": timeout_seconds,
            "max_interactions": max_interactions if max_interactions is not None else spec.limits.get(
                "max_interactions", DEFAULT_REPLAY_CONFIG["max_interactions"],
            ),
        })
        return evaluate_spec(pinned, host=self.host, case_index=case_index, judge=self.judge, feedback=self.feedback)

    def rejudge(self, spec, *, case_index, result, retry_external_blocked=False):
        import copy

        from .judging import judge_checklist
        from .policy import normalize_checklist_report
        from .runner import adjudicate_results

        case = spec.cases[case_index]
        pairs = copy.deepcopy(result.get("cases") or [])
        if len(pairs) != 1:
            raise ValueError("Archived Case must contain one branch pair")
        branches = {b: pairs[0].get(b) or {} for b in ("baseline", "candidate")}
        statuses = {"assessment_pending", "external_blocked"} if retry_external_blocked else {"assessment_pending"}
        for branch in branches.values():
            prior = branch.get("status")
            if prior not in statuses:
                continue
            interactions = branch.get("interactions") or []
            final_only = (case.get("provenance") or {}).get("evaluation_scope") == "final_delivery"
            previous = interactions[-2].get("checklist_report") if len(interactions) > 1 else None
            report = (self.judge or judge_checklist)(
                harness={**self.host.judge_harness(), "previous_checklist_report": previous},
                checklist=copy.deepcopy(case["checks"]), interactions=interactions[-1:] if final_only else interactions,
                messages=[] if final_only else branch.get("messages") or [], artifacts=branch.get("artifacts") or [],
            )
            report = normalize_checklist_report({"checklist_report": report}, expected_checklist=case["checks"])
            if report.get("judge") not in {None, "", "not_run", "unavailable"}:
                branch["checklist_report"] = report
                branch.pop("assessment_retry", None)
                blocked = bool(report.get("external_blocked"))
                complete = report["all_satisfied"] and not blocked
                limit = branch.get("interaction_limit")
                turns = len(interactions)
                report["rounds"] = turns
                at_limit = type(limit) is int and limit > 0 and turns >= limit
                pending = bool(report.get("unassessed_count"))
                needs_continuation = not complete and not blocked and not at_limit
                if needs_continuation:
                    status = "execution_incomplete"
                else:
                    status = ("external_blocked" if blocked else "completed" if complete else
                              "assessment_pending" if pending else "checklist_incomplete")
                branch.update(completed=complete, status=status,
                              external_blocked=blocked, blocking_conditions=report.get("blocking_conditions") or [],
                              assessment_status="pending" if status == "assessment_pending" else "completed",
                              stop_reason=("execution_resume_required" if needs_continuation else
                                           "external_blocked" if blocked else
                                           "checklist_evidence_unavailable" if pending else
                                           "interaction_limit" if not complete and at_limit else
                                           "assessment_completed"),
                              ok=True)
                branch.pop("error_code", None)
            elif prior == "external_blocked" and (branch.get("checklist_report") or {}).get("judge") not in {
                None, "", "unavailable", "not_run",
            }:
                # A failed attempt to revisit the assessment is not new
                # evidence against the last successful report.
                branch["assessment_retry"] = {"status": "unavailable", "error_code": "REPLAY_JUDGE_UNAVAILABLE"}
            else:
                report.update(judge="unavailable", all_satisfied=False)
                branch["checklist_report"] = report
                branch.update(status="assessment_pending", completed=False, assessment_status="pending",
                              stop_reason="assessment_pending", error_code="REPLAY_JUDGE_UNAVAILABLE")
        return {**adjudicate_results(spec, case, branches, adapter_revision=result.get("adapter_revision", ""),
                                    runtime_type=result.get("runtime_type", "")),
                "reused_from": result.get("reused_from"), "assessment_only": True}
