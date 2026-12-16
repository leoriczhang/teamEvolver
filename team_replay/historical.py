"""Checkpointed historical comparison: only the Candidate executes in MA."""
from __future__ import annotations

import copy
from dataclasses import replace

import httpx

from teamEvolver.managed_agents import MAError
from teamEvolver.runtime import TaskAttemptStopped
from teamEvolver.runtime.blocking import run_blocking
from teamEvolver.storage.artifacts import deduplicate_artifacts

from ._util import stable_hash
from .config import DEFAULT_REPLAY_CONFIG
from .datasets.delivery_admission import assistant_reply
from .engine import make_context, treatment_for_case
from .hooks import RUNTIME_METRICS, validate_observation
from .judging import judge_checklist, original_user_turns, plan_user_followup, render_user_feedback
from .metrics import compare_efficiency
from .policy import DISCLOSURE_POLICY, normalize_checklist_report

POLL_SECONDS = 600
UNASSESSED = {None, "", "unavailable", "not_run"}


class HistoricalReplayPending(Exception):
    pass


def waiting_result(case, state):
    return {
        "status": "historical_waiting", "_historical_state": state, "baseline_mode": "original_session",
        "cases": [{"baseline": baseline_result(case), "candidate": {
            "status": "historical_waiting", "session_id": (state.get("remote") or {}).get("session_id"),
        }}],
    }


def baseline_result(case):
    provenance = case["provenance"]
    source = provenance["session_snapshot"]
    usage = provenance.get("baseline_metrics")
    turns = source.get("turns") or []
    final_turn = provenance.get("final_reply_turn")
    if usage is not None and type(final_turn) is int and 1 <= final_turn <= len(turns):
        turns = turns[:final_turn]
    scope_is_full = len(turns) == len(source.get("turns") or [])
    turns = [t for t in turns if isinstance(t, dict)]
    interactions = []
    for turn in turns:
        if turn.get("is_auto_continuation"):
            if interactions and turn.get("response_text"):
                interactions[-1]["response"] += "\n" + turn["response_text"]
        elif turn.get("prompt_text") and turn.get("prompt_role") not in {"system", "tool"}:
            interactions.append({"prompt": turn["prompt_text"], "response": turn.get("response_text") or ""})
    timestamps = [t["timestamp"] for t in turns if t.get("timestamp")]
    native_id = provenance["native_session_id"]
    recorded = source.get("metrics") or {}
    if usage is not None:
        recorded = {**recorded, **usage["values"]} if scope_is_full else usage["values"]
        recorded = {key: value for key, value in recorded.items() if key not in usage["missing"]}
    return {
        "branch": "baseline", "source": "original_session", "session_id": native_id,
        "status": "historical", "ok": bool(interactions), "completed": False,
        "interactions": interactions, "interaction_turns": len(interactions),
        "messages": (source.get("messages") if scope_is_full else None)
        or [m for turn in turns for m in turn.get("messages") or []],
        "artifacts": source.get("artifacts") or [],
        "first_user_at": timestamps[0] if timestamps else "",
        **{k: v for k, v in recorded.items() if k in RUNTIME_METRICS},
        **({"metrics_missing": usage["missing"]} if usage and usage["missing"] else {}),
    }


async def historical_step(spec, case, *, factory, harness, run_id, state, save, judge=None, feedback=None):
    """Run one short work slice. A pending return releases the worker and its lease."""
    provenance = case["provenance"]
    input_replay = provenance.get("input_replay") or {}
    if not state and input_replay.get("status") == "blocked":
        return _failure(case, {"rounds": []}, ValueError(input_replay.get("reason") or "original_input_unavailable"))
    source = {**provenance["session_snapshot"], "runtime": provenance["source_runtime"]}
    final_only = provenance.get("evaluation_scope") == "final_delivery"
    context = make_context("candidate", treatment_for_case(spec.candidate.payload, case), case, source, 0,
                           snapshot=provenance.get("context_snapshot") or {})
    context = replace(context, request_id="replay_" + stable_hash([run_id, case["case_id"]])[:32])
    state = copy.deepcopy(state or {"phase": "prepare", "prompt": case["query"], "turn": 1, "rounds": [],
                                    "disclosure_policy": DISCLOSURE_POLICY})
    session = None
    report = {}

    async def transport(name, *args):
        return await run_blocking(getattr(session, name), *args)

    def final_interaction(branch):
        response = (
            assistant_reply(source["turns"][provenance["final_reply_turn"] - 1])
            if branch.get("source") == "original_session" else branch["final_response"]
        )
        return [{"prompt": case["query"], "response": response}]

    async def assess(branch, previous=None):
        report = await run_blocking(
            judge or judge_checklist, harness={**harness, "previous_checklist_report": previous},
            checklist=case["checks"], interactions=final_interaction(branch) if final_only else branch["interactions"],
            messages=[] if final_only else branch["messages"], artifacts=branch["artifacts"],
        )
        return normalize_checklist_report(
            {**branch, "checklist_report": report}, expected_checklist=case["checks"],
        )

    try:
        session = await run_blocking(factory.open, context)
        if state["phase"] == "prepare":
            state.update(remote=await transport("prepare_detached"), phase="submit")
            await save(state)
        await transport("restore_detached", state["remote"], state["turn"])
        if state["phase"] == "submit":
            state.update(accepted_ids=await transport("submit_detached", state["prompt"]), phase="waiting")
            await save(state)
            return None
        if state["phase"] == "waiting":
            returned = await transport("poll_detached", state["accepted_ids"])
            if returned is None:
                return None
            observation, ids = returned
            observation = validate_observation(observation)
            state["remote"]["seen"].extend(ids)
            state["rounds"].append({
                "prompt": state["prompt"], "response": observation.response,
                "metrics": dict(observation.metrics or {}), "trace_id": observation.trace_id,
                "messages": list(observation.messages), "artifacts": list(observation.artifacts),
            })
            state.update(phase="judge", judge_attempts=0)
            await save(state)
        branch = _candidate(state)
        finalizing = state["phase"] == "finalize"
        report = state["report"] if finalizing else await assess(branch, state.get("previous_report"))
        limit = int(spec.limits.get("max_interactions", DEFAULT_REPLAY_CONFIG["max_interactions"]))
        if report.get("judge") in UNASSESSED:
            state["judge_attempts"] = state.get("judge_attempts", 0) + 1
            if state["judge_attempts"] < 3:
                await save(state)
                return None
        elif (not finalizing and not report["all_satisfied"] and not report.get("external_blocked")
              and (not limit or state["turn"] < limit)):
            selected, selection = await run_blocking(
                plan_user_followup, harness=harness, original=original_user_turns(case, source),
                interactions=branch["interactions"], initial_request=case["query"],
                checklist=case["checks"], report=report, disclosed_ids=set(state.get("disclosed_ids") or []),
            )
            followup = await run_blocking(
                feedback or render_user_feedback, harness=harness, response=branch["final_response"],
                positive_observations=report["positive_observations"], selected_items=selected,
                disclosed_requirements=state.get("disclosed") or [], round_number=state["turn"] + 1,
                initial_request=case["query"],
            )
            disclosed_ids = set(state.get("disclosed_ids") or [])
            for item in selected:
                if item["id"] not in disclosed_ids:
                    state.setdefault("disclosed", []).append(item["text"])
                    disclosed_ids.add(item["id"])
            state["disclosed_ids"] = sorted(disclosed_ids)
            state.setdefault("disclosures", []).append({
                "after_turn": state["turn"], "ids": [item["id"] for item in selected],
                "message": followup, "selection": selection,
            })
            state.update(prompt=followup, turn=state["turn"] + 1, phase="submit", previous_report=report)
            await save(state)
            await transport("restore_detached", state["remote"], state["turn"])
            state.update(accepted_ids=await transport("submit_detached", followup), phase="waiting")
            await save(state)
            return None
        state.update(phase="finalize", report=report)
        await save(state)
        baseline = baseline_result(case)
        if not baseline["artifacts"] and baseline["session_id"].startswith("sesn-"):
            delivery = {**baseline, "interactions": final_interaction(baseline)} if final_only else baseline
            baseline["artifacts"] = await transport("original_artifacts", delivery)
        original = await assess(baseline) if baseline["ok"] else {}
        baseline.update(checklist_report=original, completed=_passed(original))
        await transport("close_detached")
        return _result(spec, case, baseline, branch, report)
    except TaskAttemptStopped:
        # Recovery uses the saved state/effects; a stale attempt must not finalize it.
        raise
    except MAError as exc:
        if exc.status in {408, 429, 500, 502, 503, 504}:
            return None
        return _failure(case, state, exc)
    except httpx.TransportError:
        return None
    except Exception as exc:
        # Unknown submission is retried through the same effect key; never post twice.
        if state["phase"] in {"prepare", "submit"} and type(exc).__name__ == "UnknownEffect":
            return None
        if session is not None and state.get("remote"):
            try:
                await transport("close_detached")
            except Exception:
                pass
        return _failure(case, state, exc)


def _candidate(state):
    rounds = state.get("rounds") or []
    remote = state.get("remote") or {}
    return {
        "branch": "candidate", "session_id": remote.get("session_id", ""),
        "source": "candidate_replay", "execution_snapshot": remote.get("execution_snapshot") or {},
        "disclosure_policy": state.get("disclosure_policy"),
        "messages": [m for turn in rounds for m in turn["messages"]],
        "interactions": [{k: turn[k] for k in ("prompt", "response", "trace_id", "metrics")} for turn in rounds],
        "artifacts": deduplicate_artifacts([item for turn in rounds for item in turn["artifacts"]]),
        "disclosures": state.get("disclosures") or [],
        "interaction_turns": len(rounds), "final_response": rounds[-1]["response"] if rounds else "",
        **{key: sum(t["metrics"][key] for t in rounds) for key in RUNTIME_METRICS
           if rounds and all(key in t["metrics"] for t in rounds)},
    }


def _failure(case, state, error):
    reason = f"{type(error).__name__}: {error}"
    return {
        "status": "failed", "case_id": case["case_id"], "case_count": 1,
        "baseline_mode": "original_session",
        "verdict": "inconclusive", "reason": reason, "accepted": False,
        "comparison": {"winner": "inconclusive", "basis": "historical_execution_failed"},
        "cases": [{"baseline": baseline_result(case), "candidate": {
            **_candidate(state), "status": "failed", "error": reason, "ok": False, "completed": False,
        }}],
    }


def _result(spec, case, baseline, candidate, report):
    blocked = bool(report.get("external_blocked"))
    available = report.get("judge") not in UNASSESSED and not report.get("unassessed_count")
    completed = _passed(report)
    candidate.update(checklist_report=report, completed=completed, ok=True,
                     status=("completed" if completed else "external_blocked" if blocked
                             else "checklist_incomplete" if available else "assessment_pending"))
    checklists = {"baseline": baseline["checklist_report"], "candidate": report}
    # Historical and simulated user turns have different counting scopes.
    # Do not use the comparison to claim a causal efficiency improvement.
    efficiency = compare_efficiency(baseline, candidate, checklists=checklists)
    original = checklists["baseline"]
    baseline_known = (original.get("judge") not in UNASSESSED and not original.get("external_blocked")
                      and not original.get("unassessed_count"))
    winner = ("tie" if baseline["completed"] else "candidate") if completed and baseline_known else "inconclusive"
    verdict = "accept" if completed else "reject" if available and not blocked else "inconclusive"
    return {
        "status": "evaluated", "run_id": spec.run_id, "case_id": case["case_id"], "case_count": 1,
        "runtime_type": "managed-agents", "verdict": verdict, "accepted": completed,
        "baseline_mode": "original_session", "no_regression": False,
        "reason": candidate["status"], "efficiency": efficiency, "checklist": checklists,
        "comparison": {"winner": winner, "basis": "historical_checklist", "observational": True},
        "cases": [{"baseline": baseline, "candidate": candidate}],
    }


def _passed(report):
    return bool(report.get("total")) and report.get("judge") not in UNASSESSED and (
        report.get("all_satisfied") is True and not report.get("external_blocked")
        and not report.get("rule_violations")
    )
