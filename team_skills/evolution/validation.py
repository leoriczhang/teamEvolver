"""Candidate completion and full A/B assessment through the common gateway."""
from __future__ import annotations

import asyncio
import copy
from contextlib import nullcontext
from dataclasses import replace

from team_replay._util import stable_hash
from team_replay.comparison import compare_replay_pair
from team_replay.completion import candidate_complete
from team_replay.config import DEFAULT_REPLAY_CONFIG
from team_replay.contracts import skill_replay_spec
from team_replay.datasets.candidate_selection import dataset_groups
from team_replay.datasets.historical import is_historical
from team_replay.historical import HistoricalReplayPending, waiting_result
from team_replay.policy import select_replay_cases
from team_replay.runner import aggregate_results
from team_replay.runtime_matrix import evaluate_runtime_compatibility
from teamEvolver.runtime.blocking import run_blocking


class TrueReplayValidator:
    def __init__(self, gateway):
        self.gateway = gateway

    async def __call__(self, job: dict, config, *, cached=None, on_case=None, execution_id="") -> dict:
        spec = skill_replay_spec(job, account_id=str(config.get("account_id", "default")))
        spec = replace(spec, metadata={
            **spec.metadata, "dataset_hash": stable_hash(job.get("replay_cases", [])),
            "baseline_revision": spec.baseline.revision, "candidate_hash": stable_hash(spec.candidate.payload),
        }, limits={**spec.limits, "max_interactions": int(config.get(
            "max_interactions", config.get("replay_max_interactions", DEFAULT_REPLAY_CONFIG["max_interactions"]),
        ))})
        if not spec.cases:
            return {"verdict": "inconclusive", "runtime_gate": {"status": "inconclusive"}}
        saved = dict(cached or {})
        concurrency = config.get("concurrency")
        semaphore = asyncio.Semaphore(concurrency) if concurrency else nullcontext()
        selected = select_replay_cases(job.get("replay_cases") or [])
        method = job.get("validation_method", "full_ab")
        lightweight = method == "candidate_execution"

        async def execute(window, index):
            case = spec.cases[index]
            case_id = case["case_id"]
            preparation_error = (job.get("ma_errors") or {}).get(case_id)
            if preparation_error:
                result = {
                    "status": "blocked", "case_id": case_id, "case_count": 1,
                    "verdict": "inconclusive", "accepted": False, "cases": [],
                    "reason": preparation_error,
                    "comparison": {"winner": "inconclusive", "basis": "case_preparation_blocked"},
                }
                if on_case is not None:
                    await on_case(case, result)
                return window, result
            prior = saved.get(case_id) or {}
            historical = is_historical(case)
            if case_id in saved and prior.get("status") != "historical_waiting":
                result = saved[case_id]
                if not historical and any(pair.get(branch, {}).get("status") == "assessment_pending"
                       for pair in result.get("cases") or []
                       for branch in (("candidate",) if lightweight else ("baseline", "candidate"))):
                    rejudge = getattr(self.gateway, "rejudge", None)
                    if rejudge:
                        result = await run_blocking(rejudge, spec, case_index=index, result=result)
                pairs = result.get("cases") or []
                if not result.get("comparison") and len(pairs) == 1 and result.get("checklist"):
                    result = {**result, "comparison": compare_replay_pair(
                        pairs[0], result["checklist"], result.get("efficiency") or {},
                        runtime_type=result.get("runtime_type", ""), method=method,
                        materials=case.get("materials") or [], subject_kind=spec.subject_kind,
                    )}
                if on_case is not None and (result.get("reused_from") or result.get("assessment_only")):
                    await on_case(case, result)
                return window, result
            async with semaphore:
                try:
                    if historical:
                        async def save(state):
                            if on_case is not None:
                                await on_case(case, waiting_result(case, state))

                        result = await self.gateway.historical_step(
                            spec, case, run_id=execution_id or spec.run_id,
                            state=prior.get("_historical_state"), save=save,
                        )
                        if result is None:
                            return window, None
                    else:
                        result = await run_blocking(
                            self.gateway.evaluate, spec, case_index=index,
                            timeout_seconds=int(job.get("execution_timeout_seconds", config.get(
                                "timeout_seconds", config.get("replay_timeout_seconds",
                                                              DEFAULT_REPLAY_CONFIG["timeout_seconds"]),
                            ))),
                            max_interactions=spec.limits["max_interactions"],
                        )
                except Exception as exc:
                    result = {
                        "status": "failed", "case_id": case_id, "case_count": 1,
                        "verdict": "inconclusive", "accepted": False, "cases": [],
                        "reason": f"{type(exc).__name__}: {exc}",
                        "runtime_type": case.get("provenance", {}).get("source_runtime", {}).get("type", ""),
                    }
                provenance = case.get("provenance") or {}
                target = (job.get("ma_records") or {}).get(case_id)
                if target:
                    completed = candidate_complete(result) if lightweight else result.get("accepted") is True
                    result["target_validation"] = {
                        target["connection_id"]: {
                            "status": result.get("status"), "accepted": completed,
                            "verdict": "accept" if completed and lightweight else result.get("verdict"),
                            "config_hash": target["config_hash"],
                            "connection_revision": target["connection_revision"],
                            "runtime_hash": target["runtime_hash"],
                            "binding_hash": target["binding_hash"],
                        },
                    }
                for pair in result.get("cases") or []:
                    pair.update(
                        case_id=case_id, query=case["query"], provenance=copy.deepcopy(provenance),
                        dataset_id=provenance.get("dataset_id") or "current",
                        dataset_name=provenance.get("dataset_name") or "当次数据集",
                        selection=provenance.get("replay_selection") or "current",
                    )
                    for branch in ("baseline", "candidate"):
                        side = pair.setdefault(branch, {})
                        side.update(instruction=case["query"], turn_num=provenance.get("turn_num"))
                        side.setdefault("session_id", provenance.get("session_id", ""))
                if on_case is not None:
                    await on_case(case, result)
                return window, result

        if lightweight:
            results = []
            # Reuse a matching completion before opening any new Session.
            ordered = sorted(selected, key=lambda x: not candidate_complete(saved.get(spec.cases[x[1]]["case_id"], {})))
            for window, index in ordered:
                result = await execute(window, index)
                results.append(result)
                if result[1] is None or candidate_complete(result[1]):
                    break
        else:
            results = await asyncio.gather(*(execute(window, index) for window, index in selected))
        if any(result is None for _, result in results):
            raise HistoricalReplayPending
        runtime_results = [result for _, result in results]
        summary = aggregate_results(results)
        historical_modes = {is_historical(spec.cases[index]) for _, index in selected}
        has_historical = True in historical_modes
        if not lightweight and (excluded := job.get("excluded_methodology_cases")):
            summary.update(verdict="inconclusive", accepted=False, no_regression=False,
                           reason="One or more methodology Cases could not be frozen")
            summary["comparison"] = {
                **summary["comparison"], "winner": "inconclusive", "basis": "incomplete_case_evidence",
                "excluded_case_ids": excluded,
            }
            summary["decision_policy"] = {
                **summary.get("decision_policy", {}), "verdict": "inconclusive", "accepted": False,
            }
        policy = copy.deepcopy(job.get("runtime_validation_policy") or {})
        if not policy.get("required_runtimes"):
            policy["required_runtimes"] = sorted({
                str(case.get("provenance", {}).get("source_runtime", {}).get("type") or "")
                for case in spec.cases
            } - {""})
        gate = evaluate_runtime_compatibility(policy, runtime_results)
        succeeded = sum(
            result.get("status") == "evaluated"
            and bool(result.get("cases"))
            and all(case.get(branch, {}).get("completed") is True
                    for case in result["cases"] for branch in ("baseline", "candidate"))
            for result in runtime_results
        )
        completed_candidates = sum(candidate_complete(result) for result in runtime_results)
        by_case = {result.get("case_id", ""): result for result in runtime_results}
        datasets = []
        for group in dataset_groups(spec.cases):
            ids = set(group["case_ids"])
            outputs = [(case_id, by_case[case_id]) for case_id in group["case_ids"] if case_id in by_case]
            dataset_result = aggregate_results(outputs)
            dataset_result["candidate_completed"] = sum(candidate_complete(r) for _, r in outputs)
            datasets.append({
                **group, "total": len(ids), "completed": len(outputs), "result": dataset_result,
                "inputs": [copy.deepcopy(dict(case)) for case in spec.cases if case["case_id"] in ids],
            })
        issues = [violation for result in runtime_results for pair in result.get("cases") or []
                  for violation in (pair.get("candidate", {}).get("checklist_report") or {}).get("rule_violations", [])]
        basic = {"status": "passed" if completed_candidates and not issues else "inconclusive",
                 "scope": job.get("validation_scope", "complete_task"), "issues": issues}
        if lightweight:
            verdict = "reject" if issues else "accept" if completed_candidates else "inconclusive"
            gate = {"status": "passed" if verdict == "accept" else verdict,
                    "reason": "Selected Candidate completion; no assertion about other Runtimes",
                    "target_matrix": {
                        ident: {**entry, "accepted": candidate_complete(result) and not issues}
                        for result in runtime_results
                        for ident, entry in (result.get("target_validation") or {}).items()
                    }}
        else:
            verdict = summary.get("verdict") or "inconclusive"
        return {
            **summary, "verdict": verdict, "accepted": verdict == "accept", "runtime_gate": gate,
            "reason": ({"accept": "Selected Candidate checklist satisfied",
                        "reject": "Selected Candidate violated execution rules",
                        "inconclusive": "Selected Candidate checklist incomplete"}[verdict]
                       if lightweight else summary.get("reason", "")),
            "total": len(selected), "completed": len(results), "succeeded": succeeded,
            "failed": len(results) - (completed_candidates if lightweight else succeeded),
            "datasets": datasets, "sampling": copy.deepcopy(job.get("replay_sampling") or {}),
            "validation_method": method, "validation_scope": job.get("validation_scope", "complete_task"),
            "validation_scope_kind": job.get("validation_scope_kind", "complete_task"),
            "basic_validation": basic, "candidate_completed": completed_candidates,
            "ab_completed": 0 if has_historical else succeeded,
            "ab_verdict": "not_run" if has_historical else summary.get("verdict") or "inconclusive",
            "assessment": job.get("assessment"), "issues": issues,
            "mode": "candidate_execution" if lightweight else "true_replay",
        }
