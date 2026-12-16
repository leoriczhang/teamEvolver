"""Replay Worker: saved inputs, fixed adapter, fenced checkpoints and outcomes."""

from __future__ import annotations

import asyncio
import copy
from contextlib import nullcontext
from dataclasses import asdict

from teamEvolver.runtime import HandlerResult, TaskAttemptStopped
from teamEvolver.runtime.blocking import run_blocking

from .adapters.guard import GuardedFactory
from .contracts import ReplaySpec, ReplayTreatment
from .datasets.historical import is_historical
from .datasets.schema import DATASET_SCHEMA
from .datasets.synthesis_handler import synthesize
from .engine import make_context, treatment_for_case
from .execution import run_branch
from .historical import POLL_SECONDS, historical_step, waiting_result
from .hooks import validate_observation
from .integration import host_for
from .repository import ReplayRepository
from .runner import aggregate_results, evaluate_case
from .schemas import spec_from_dict
from .slots import ReplayCapacityUnavailable, execute_with_replay_lease, replay_slot


async def run(task, services):
    domain = task.subject_type.removesuffix("_replay")
    repo = ReplayRepository(services.tx)
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        record = await repo.get(conn, domain, task.payload_ref)
        outputs = await repo.cases(conn, domain, task.payload_ref)
    if record["input_hash"] != task.payload_hash:
        return HandlerResult.fail("replay_input_hash_mismatch")
    if record["result"] is not None:
        return HandlerResult.succeed(task.task_id)
    payload = record["input"]
    if payload["operation"] == "adapter_test":
        return await test_adapter(task, services, repo, payload)
    if payload["operation"] == "synthesis":
        return await synthesize(task, services, repo, payload)
    if payload["operation"] == "candidate_source":
        from .datasets.candidate_sources import synthesize_candidate_source

        return await synthesize_candidate_source(task, services, repo, payload)
    from .preparation import prepare_cases, skill_baseline_policy
    payload = copy.deepcopy(payload)
    case_container = payload["spec"]["dataset"] if payload["spec"] else payload["dataset"]["execution_document"]
    policy = None
    if domain == "skill":
        spec = payload["spec"]
        versions = (spec.get("metadata") or {}).get("skill_versions")
        if not versions and spec["subject"]["kind"] == "skill":
            versions = {spec["subject"]["id"]: spec["branches"]["baseline"]["revision"]}
        policy = skill_baseline_policy(spec["branches"]["baseline"]["payload"],
                                       spec["branches"]["candidate"]["payload"], versions=versions)
    elif domain == "dataset":
        dataset = payload["dataset"]
        policy = skill_baseline_policy(dataset.get("skill_treatment"), versions=dataset.get("skill_versions"))
    prepared = await prepare_cases(task, services, case_container["cases"],
                                   task.subject_id if domain == "skill" else "",
                                   records=payload.get("ma_records"), skill_policy=policy)
    if prepared is not None:
        case_container["cases"] = prepared["cases"]
        payload.update(ma_records=prepared["ma_records"], ma_errors=prepared["ma_errors"])
    options = payload["options"]
    spec = spec_from_dict(payload["spec"]) if payload["spec"] else None
    cases = list(spec.cases) if spec else payload["dataset"]["execution_document"]["cases"]
    try:
        async with replay_slot(task, services) as (slot, owner):
            return await execute_with_replay_lease(task, services, slot, owner, _execute_run(
                task, services, repo, payload, domain, options, spec, cases, outputs, slot, owner,
            ))
    except ReplayCapacityUnavailable as wait:
        return wait.defer()


async def _execute_run(task, services, repo, payload, domain, options, spec, cases, outputs, slot, owner):
    try:
        host = await host_for(payload, services, task.tenant_id, task=task)
    except ValueError:
        return HandlerResult.fail("replay_adapter_unavailable")
    factory = host.resolve_replay_factory(str((spec.runtime if spec else {}).get("type", "")), {})
    factory = GuardedFactory(factory, task, services, slot, owner)
    judge = services.extras.get("replay_judge")
    feedback = services.extras.get("replay_feedback")
    concurrency = options.get("concurrency")
    semaphore = asyncio.Semaphore(concurrency) if concurrency else nullcontext()

    async def execute(case):
        async with semaphore:
            return await execute_one(case)

    async def execute_one(case):
        prior = outputs.get(case["case_id"])
        if prior is not None and prior.get("status") != "historical_waiting":
            return True

        async def save(result):
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.tasks.require_current(conn, task)
                await repo.save_case(conn, tenant_id=task.tenant_id, domain=domain, run_id=task.task_id,
                                     case=case, result=result)

        async def historical():
            active_spec = spec
            if active_spec is None:
                treatment = ReplayTreatment("skill", "", payload["dataset"].get("skill_treatment") or {})
                active_spec = ReplaySpec(
                    task.task_id, "skill", task.subject_id or "dataset", DATASET_SCHEMA,
                    (case,), ReplayTreatment("original_session", ""), treatment, limits=options,
                )

            async def checkpoint(state):
                await save(waiting_result(case, state))

            return await historical_step(
                active_spec, case, factory=factory, harness=host.judge_harness(), run_id=task.task_id,
                state=(prior or {}).get("_historical_state"), save=checkpoint, judge=judge, feedback=feedback,
            )

        def evaluate():
            try:
                if case["case_id"] in payload.get("ma_errors", {}):
                    return {"status": "unavailable", "ok": False, "completed": False,
                            "verdict": "inconclusive", "reason": payload["ma_errors"][case["case_id"]]}
                if spec:
                    return evaluate_case(spec, copy.deepcopy(case), host=host, factory=factory,
                                         judge=judge, feedback=feedback)
                source = copy.deepcopy(case.get("provenance", {}).get("session_snapshot") or {})
                source["runtime"] = case.get("provenance", {}).get("source_runtime") or source.get("runtime") or {}
                treatment = treatment_for_case(payload["dataset"].get("skill_treatment"), case)
                context = make_context("baseline", treatment, case, source, options["timeout_seconds"],
                                       snapshot=case.get("provenance", {}).get("context_snapshot") or {})
                call = {}
                if judge:
                    call["judge"] = judge
                if feedback:
                    call["feedback"] = feedback
                return run_branch(factory, context, case, harness=host.judge_harness(),
                                  max_interactions=options["max_interactions"], **call)
            except TaskAttemptStopped:
                raise
            except Exception:
                return {"status": "failed", "ok": False, "completed": False, "accepted": False,
                        "verdict": "inconclusive", "reason": "Replay execution unavailable"}
        uses_original = is_historical(case) and case["case_id"] not in payload.get("ma_errors", {})
        result = await historical() if uses_original else await run_blocking(evaluate)
        if result is None:
            return None
        await save(result)
        outputs[case["case_id"]] = result
        return True
    work_items = [asyncio.create_task(execute(case)) for case in cases]
    try:
        results = await asyncio.gather(*work_items)
    finally:
        for work in work_items:
            if not work.done():
                work.cancel()
        await asyncio.gather(*work_items, return_exceptions=True)
    if any(result is None for result in results):
        return HandlerResult.defer("ma_replay_waiting", backoff_seconds=POLL_SECONDS)
    if spec:
        result = next(iter(outputs.values())) if len(outputs) == 1 else aggregate_results(
            [(case["case_id"], outputs[case["case_id"]]) for case in cases],
        )
    else:
        def completed(result):
            return result.get("completed") is True or (
                result.get("baseline_mode") == "original_session" and result.get("accepted") is True
            )

        from .policy import assessment_pending

        result = {"status": "completed", "total": len(cases), "completed": len(outputs),
                  "succeeded": sum(completed(r) for r in outputs.values()),
                  "failed": sum(not completed(r) and not assessment_pending(r) for r in outputs.values()),
                  "unassessed": sum(assessment_pending(r) and not completed(r) for r in outputs.values()),
                  "cases": outputs}
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        await repo.finish(conn, domain, task.task_id, result)
    return HandlerResult.succeed(task.task_id)


def register_handlers():
    return {"replay.run": run, "dataset.run": run}


async def test_adapter(task, services, repo, payload):
    raw = payload["options"]["test"]
    context = raw["context"]
    test_host = await host_for({"config": payload["config"], "adapter": raw}, services, task.tenant_id)
    factory = test_host.resolve_replay_factory("", {})
    guarded = GuardedFactory(factory, task, services, None, "")
    def test():
        replay_context = make_context(
            "baseline", context.get("skill"), {"materials": context.get("materials", [])},
            {"runtime": {"type": context["runtime_type"]}}, min(120, int(context.get("timeout_seconds", 30))),
            snapshot=context.get("context_snapshot", {}),
        )
        session = guarded.open(replay_context)
        try:
            return {"observation": asdict(validate_observation(session.send(raw["query"])))}
        finally:
            session.close()
    result = await asyncio.to_thread(test)
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        await repo.finish(conn, "skill", task.task_id, result)
    return HandlerResult.succeed(task.task_id)
