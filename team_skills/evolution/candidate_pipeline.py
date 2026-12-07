"""Candidate command acceptance and the fenced central validation/publish flow."""
from __future__ import annotations

import asyncio

from team_replay._util import stable_hash
from team_replay.adapters.repository import ReplayAdapterRepository
from team_replay.config import load_replay_config
from team_replay.datasets.candidate_selection import freeze_candidate_cases
from team_replay.repository import ReplayRepository
from team_skills.candidates.repository import BASELINE_FUSION_ACTOR, CandidateRepository, CandidateStateError
from team_skills.candidates.static_checks import validate_candidate_bundle
from team_skills.config import SkillsModuleConfig
from team_skills.evolution.assessment import METHODS, REPLAY_METHODS, assess, assessment_gate
from team_skills.evolution.history import skill_payload
from team_skills.evolution.rebase import current_baseline, rebase_candidate
from team_skills.evolution.repository import EvolutionRepository, digest, lock_key
from team_skills.library.bundle import bundle_tree_sha256, decode_bundle_payload, encode_bundle_payload
from team_skills.library.publication_policy import (
    REPLAY_REQUIRED,
    changed_paths,
    experience_only,
    experience_path,
    experience_review_errors,
    full_ab_passed,
)
from team_skills.library.repository import SkillLibraryError, SkillLibraryRepository
from team_skills.library.store import snapshot
from teamEvolver.config_runtime import ConfigRepository
from teamEvolver.runtime import HandlerResult


async def enqueue_command(conn, services, *, tenant_id, command_id, kind, request, payload, worker_kind=None):
    repo = EvolutionRepository(services.tx)
    command, created = await repo.accept(
        conn, tenant_id=tenant_id, command_id=command_id, kind=kind, request=request, payload=payload,
    )
    if created:
        await services.tasks.enqueue(
            conn, tenant_id=tenant_id, task_id=command_id, kind=worker_kind or kind, subject_type="skill_command",
            subject_id=command_id, schema_version="1", dedupe_key=command_id,
            payload_ref=command_id, payload_hash=command["payload_hash"],
            config_revision=int(command["payload"]["config_revision"]),
        )
    return command, created


async def validation_evidence(conn, tx, item):
    repo = EvolutionRepository(tx)
    evidence = await repo.evidence(conn, item["skill_name"], limit=8)
    source_name = (item["detail"].get("evolution_context") or {}).get("skill_name")
    if source_name and source_name != item["skill_name"]:
        # Creation can rename the no-skill group. Keep the active source
        # Evidence that produced this Candidate, alongside target history.
        session_ids = set(item["detail"].get("session_ids") or [])
        source = [e for e in await repo.evidence(conn, source_name, limit=200)
                  if e["session_id"] in session_ids]
        source_ids = {e["session_id"] for e in source}
        evidence = (source + [e for e in evidence if e["session_id"] not in source_ids])[:8]
    return evidence


async def recover_failed_validation(conn, services, *, tenant_id, candidate_id):
    """Release a terminal failed command without inventing a validation verdict."""
    repo = CandidateRepository(services.tx)
    item = await repo.require(conn, candidate_id, for_update=True)
    if item["status"] != "validating" or not item["validate_task_id"]:
        return item
    task = await services.tasks.get(conn, task_id=item["validate_task_id"])
    if not task or task["kind"] != "skill.validate" or task["status"] not in {"failed", "cancelled"}:
        return item
    reason = f"Validation task {task['task_id']} {task['status']}: {task['error_code']}"
    evaluation = item["evaluation"] or {
        "status": "failed", "candidate_revision": item["revision"], "recommended_publish": False,
        "replay": {"status": "failed", "reason": reason},
    }
    return await repo.transition(
        conn, tenant_id=tenant_id, candidate_id=candidate_id, to_status="open",
        expected_revision=item["revision"], actor="validation-recovery", reason=reason,
        validate_task_id="", evaluation=evaluation,
    )


async def recover_failed_validations(services, tenant_id):
    repo = CandidateRepository(services.tx)
    ids, offset = [], 0
    async with services.tx.tenant_tx(tenant_id) as conn:
        while True:
            page, total = await repo.list(conn, scope="open", limit=200, offset=offset, compact=True)
            ids.extend(item["candidate_id"] for item in page if item["status"] == "validating")
            offset += len(page)
            if not page or offset >= total:
                break
    for candidate_id in ids:
        async with services.tx.tenant_tx(tenant_id) as conn:
            await recover_failed_validation(conn, services, tenant_id=tenant_id, candidate_id=candidate_id)


async def submit_validation(conn, services, *, tenant_id: str, candidate_id: str,
                            command_id: str, config, actor: str, revision: int | None,
                            mode: str = "evaluate", validation_method: str = "auto") -> dict:
    if mode not in {"evaluate", "auto", "force"}:
        raise SkillLibraryError("mode must be evaluate, auto or force")
    if mode == "force" and (actor == "evolution" or revision is None):
        raise SkillLibraryError("Force publication requires an operator and the reviewed revision")
    if not isinstance(validation_method, str) or validation_method not in METHODS:
        raise SkillLibraryError("validation_method must be auto, candidate_execution or full_ab")
    if revision is not None and (type(revision) is not int or revision < 1):
        raise SkillLibraryError("candidate_revision must be a positive integer")
    repo = CandidateRepository(services.tx)
    preview = await repo.require(conn, candidate_id)
    head = await SkillLibraryRepository(services.tx).lock_evolution_head(conn, preview["skill_name"])
    item = await recover_failed_validation(conn, services, tenant_id=tenant_id, candidate_id=candidate_id)
    expected = item["revision"] if revision is None else revision
    requested_method = validation_method
    request = {"candidate_id": candidate_id, "revision": expected, "mode": mode}
    if requested_method != "auto":
        request["validation_method"] = requested_method
    await lock_key(conn, tenant_id, f"command:{command_id}")
    existing = await EvolutionRepository(services.tx).command(conn, command_id)
    if existing:
        retry = {**request, "revision": existing["payload"].get("revision")} if revision is None else request
        if existing["request_hash"] != digest(retry):
            raise CandidateStateError("Idempotency-Key was used for a different validation")
        return existing
    repo._check_revision(item, expected)
    if item["status"] != "open":
        raise CandidateStateError("candidate is already validating or processed")
    if not current_baseline(item, head):
        if mode != "evaluate":
            raise CandidateStateError("The Skill has a new version; re-evaluate to merge and review a new revision")
        item = await rebase_candidate(
            conn, services.tx, tenant_id=tenant_id, item=item, head=head, limits=config.bundle_limits,
        )
        expected = request["revision"] = item["revision"]
    cloud = snapshot(services.tx)
    publication_target = (
        cloud.candidate_target(item["skill_name"], item["detail"])
        if cloud is not None and cloud.connections and mode != "evaluate" else None
    )
    bundle = await repo.read_bundle(conn, candidate_id)
    baseline = {}
    if item["base_version"]:
        baseline = (decode_bundle_payload(item["detail"]["baseline_bundle"])
                    if item["detail"].get("baseline_bundle")
                    else await SkillLibraryRepository(services.tx).read_version_bundle(
                        conn, item["skill_name"], item["base_version"], local=True,
                    ))
    lightweight = experience_only(baseline, bundle)
    if mode == "auto" and actor == "evolution" and any(
        experience_path(path) and path in bundle for path in changed_paths(baseline, bundle)
    ):
        raise CandidateStateError("Candidates adding experience require a manual publication action")
    if lightweight and mode == "auto":
        review = item.get("evaluation") or {}
        if (review.get("validation_method") != "experience_only"
                or review.get("candidate_revision") != expected or review.get("recommended_publish") is not True):
            raise CandidateStateError("Review the experience diff and run lightweight checks before publication")
    if not lightweight and mode != "force":
        if requested_method == "candidate_execution":
            raise SkillLibraryError(REPLAY_REQUIRED)
        validation_method = "full_ab"
    payload = {
        **request, "actor": actor, "config_revision": config.revision, "config": config.config,
        "bundle": encode_bundle_payload(bundle), "baseline": encode_bundle_payload(baseline) if baseline else None,
        "skill_name": item["skill_name"], "base_version": item["base_version"],
        "detail": item["detail"], "tree_sha256": item["tree_sha256"],
        "validation_method": validation_method,
        "connection_id": (publication_target["connection_id"] if publication_target
                          else cloud.selected if cloud is not None else ""),
        "publication_target": publication_target,
    }
    if mode == "force":
        payload["operator_decision"] = "Operator selected force publication of this candidate revision"
        return await enqueue_validation(conn, services, tenant_id, command_id, request, payload)
    if lightweight:
        if mode != "evaluate":
            payload["experience_reviewed_revision"] = expected
        return await enqueue_validation(conn, services, tenant_id, command_id, request, payload)
    payload["evidence"] = await validation_evidence(conn, services.tx, item)
    manual = item["detail"].get("manual_reprocess") or {}
    if manual:
        source = await EvolutionRepository(services.tx).command(conn, manual.get("command_id", ""))
        if not source or source["kind"] != "skill.evolve" or source["payload"].get("reprocess") is not True:
            raise CandidateStateError("manual reprocess provenance is unavailable")
        allowed = set(source["payload"]["session_ids"]) & set(manual.get("session_ids") or [])
        explicit = [e for e in manual.get("evidence") or [] if e.get("session_id") in allowed]
        payload["evidence"] = explicit + [
            e for e in payload["evidence"] if e["session_id"] not in allowed
        ]
    replay_config = await load_replay_config(
        services.extras.get("config_repo") or ConfigRepository(services.tx), conn,
    )
    adapter = await ReplayAdapterRepository(services.tx).binding(conn)
    payload["replay_config"] = {"revision": replay_config.revision, "config": replay_config.config}
    payload["replay_adapter"] = {
        key: adapter[key] for key in ("adapter_id", "revision", "source_hash")
    } if adapter else None
    active = services.extras.get("ma_active_connections")
    active_connections = await active(tenant_id, conn=conn) if active else None
    fingerprints = services.extras.get("ma_automatic_fingerprints")
    current_execution = await fingerprints(tenant_id, conn=conn) if fingerprints else None
    payload["detail"] = await freeze_candidate_cases(
        conn, services.tx, tenant_id=tenant_id, candidate_id=candidate_id, skill_name=item["skill_name"],
        detail=item["detail"], seed=command_id, active_ma_connections=active_connections,
        execution_fingerprints=current_execution,
    )
    if validation_method == "full_ab" and item["detail"].get("selected_methodology_ids"):
        selected = {case["case_id"] for case in payload["detail"].get("replay_cases") or []}
        payload["detail"]["excluded_methodology_cases"] = sorted(
            {case["case_id"] for case in item["detail"].get("replay_cases") or []} - selected
        )
    freeze_ma = services.extras.get("ma_freeze_replay")
    if freeze_ma:
        payload["ma_records"], payload["ma_errors"] = {}, {}
        for case in payload["detail"].get("replay_cases") or []:
            try:
                payload["ma_records"].update(await freeze_ma(tenant_id, [case], item["skill_name"], conn=conn))
            except ValueError as exc:
                payload["ma_errors"][case["case_id"]] = str(exc)
        required_query = services.extras.get("ma_required_targets")
        required = await required_query(tenant_id, item["skill_name"], conn=conn) if required_query else []
        payload["required_targets"] = required
        policy = dict(payload["detail"].get("runtime_validation_policy") or {})
        policy["required_targets"] = required
        payload["detail"]["runtime_validation_policy"] = policy
    return await enqueue_validation(conn, services, tenant_id, command_id, request, payload)


async def enqueue_validation(conn, services, tenant_id, command_id, request, payload):
    command, _ = await enqueue_command(
        conn, services, tenant_id=tenant_id, command_id=command_id, kind="skill.validate",
        request=request, payload=payload,
    )
    await CandidateRepository(services.tx).transition(
        conn, tenant_id=tenant_id, candidate_id=payload["candidate_id"], to_status="validating",
        actor=payload["actor"], expected_revision=payload["revision"], validate_task_id=command_id,
    )
    return command


async def load_command(task, services, *, command_kind=None) -> dict:
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        command = await EvolutionRepository(services.tx).command(conn, task.payload_ref)
    if not command or command["kind"] != (command_kind or task.kind):
        raise ValueError("skill command not found or wrong kind")
    if digest(command["payload"]) != task.payload_hash or command["payload_hash"] != task.payload_hash:
        raise ValueError("skill command payload hash mismatch")
    return command


async def refresh_validation_head(services, name):
    cloud = snapshot(services.tx)
    if cloud and cloud.managed(name):
        await cloud.provider.refresh(cloud, name)


async def release_stale_validation(conn, repo, task, p, head):
    item = await repo.require(conn, p["candidate_id"], for_update=True)
    if (item["revision"] != p["revision"] or item["status"] != "validating"
            or item["validate_task_id"] != task.task_id):
        return {"status": "stale"}
    if not current_baseline(item, head):
        result = {"status": "baseline_changed", "accepted": False,
                  "reason": "Skill advanced during validation; merge and re-evaluate before publication"}
        await repo.transition(
            conn, tenant_id=task.tenant_id, candidate_id=p["candidate_id"], to_status="open",
            actor=p["actor"], expected_revision=p["revision"], reason=result["reason"],
            decision=result, validate_task_id="",
        )
        return result
    return None


async def run_validation(task, services) -> HandlerResult:
    command = await load_command(task, services)
    if command["result"] is not None:
        return HandlerResult.succeed(task.payload_ref)
    p = command["payload"]
    repo = CandidateRepository(services.tx)
    history = EvolutionRepository(services.tx)
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        item = await repo.require(conn, p["candidate_id"])
    if item["revision"] != p["revision"] or item["validate_task_id"] != task.task_id or item["status"] != "validating":
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            await history.finish(conn, task.task_id, {"status": "stale"})
        return HandlerResult.succeed(task.task_id)
    forced = p["mode"] == "force" and bool(p.get("operator_decision")) and p["actor"] != "evolution"
    bundle = decode_bundle_payload(p["bundle"]) if p["mode"] != "force" or forced else {}
    baseline = decode_bundle_payload(p["baseline"]) if p.get("baseline") else {}
    lightweight = experience_only(baseline, bundle)
    hands_off = p["actor"] == "evolution" and any(
        experience_path(path) and path in bundle for path in changed_paths(baseline, bundle)
    )
    if not forced and not lightweight and p["mode"] != "evaluate" and (
        p["mode"] == "force" or p.get("validation_method") != "full_ab"
    ):
        # Do not revive old queued overrides that predate this explicit publication path.
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            await SkillLibraryRepository(services.tx).lock_evolution_head(conn, p["skill_name"])
            item = await repo.require(conn, p["candidate_id"], for_update=True)
            if (item["revision"] != p["revision"] or item["validate_task_id"] != task.task_id
                    or item["status"] != "validating"):
                result = {"status": "stale"}
            else:
                await repo.transition(
                    conn, tenant_id=task.tenant_id, candidate_id=p["candidate_id"], to_status="open",
                    actor=p["actor"], expected_revision=p["revision"], reason="Replay is required",
                    validate_task_id="",
                )
                result = {"status": "blocked", "accepted": False,
                          "reason": "Candidate publication requires replay; submit a new validation"}
            await history.finish(conn, task.task_id, result)
        return HandlerResult.succeed(task.task_id)
    if bundle_tree_sha256(bundle) != item["tree_sha256"]:
        raise CandidateStateError("Frozen Candidate bytes do not match the revision being validated")
    candidate = skill_payload(p["skill_name"], bundle)
    candidate["file_changes"] = p["detail"].get("file_changes") or []
    static = await asyncio.to_thread(validate_candidate_bundle, candidate)
    if errors := experience_review_errors(baseline, bundle):
        static = {**static, "passed": False, "errors": [*static["errors"], *errors]}
    if lightweight or forced:
        await refresh_validation_head(services, p["skill_name"])
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            head = await SkillLibraryRepository(services.tx).lock_evolution_head(conn, p["skill_name"])
            result = await release_stale_validation(conn, repo, task, p, head)
            if result is None:
                verdict = "accept" if static["passed"] else "reject"
                evaluation = (item.get("evaluation") or {}) if forced else {
                    "status": "evaluated", "candidate_revision": p["revision"],
                    "recommended_publish": static["passed"], "static_validation": static,
                    "validation_method": "experience_only",
                    "replay": {"validation_method": "experience_only", "verdict": verdict, "status": "not_required"},
                }
                item = item if forced else await repo.record_verdict(
                    conn, tenant_id=task.tenant_id, candidate_id=p["candidate_id"], revision=p["revision"],
                    verdict=verdict, evaluation=evaluation, task_id=task.task_id,
                )
                if item is None:
                    result = {"status": "stale"}
                elif static["passed"] and (forced or (
                    p["mode"] == "auto" and p["actor"] != "evolution"
                    and p.get("experience_reviewed_revision") == p["revision"]
                )):
                    if forced:
                        item = await repo.transition(
                            conn, tenant_id=task.tenant_id, candidate_id=p["candidate_id"], to_status="open",
                            actor=p["actor"], expected_revision=p["revision"],
                            reason="Force publication package checked",
                        )
                    result = await publish_candidate(conn, task, services, p, item, bundle, verdict)
                elif forced:
                    await repo.transition(
                        conn, tenant_id=task.tenant_id, candidate_id=p["candidate_id"], to_status="open",
                        actor=p["actor"], expected_revision=p["revision"], validate_task_id="",
                        reason="Force publication failed package checks",
                    )
                    result = {"status": "blocked", "accepted": False, "reason": "; ".join(static["errors"])}
                elif p["mode"] != "evaluate":
                    result = {"status": "blocked", "accepted": False, "evaluation": evaluation,
                              "reason": "Experience publication requires review of this revision"}
                else:
                    result = {"status": "evaluated", "evaluation": evaluation}
            await history.finish(conn, task.task_id, result)
        return HandlerResult.succeed(task.task_id)
    replay = services.extras.get("skill_replay")
    job = {
        **p["detail"], "job_id": p["candidate_id"], "candidate_revision": p["revision"],
        "candidate_skill": candidate, "current_skill": skill_payload(p["skill_name"], baseline),
        "baseline_ref": {"revision": p["base_version"]}, "skill_ids": [p["skill_name"]],
        "replay_config": p.get("replay_config"), "replay_adapter": p.get("replay_adapter"),
        "ma_records": p.get("ma_records") or {}, "required_targets": p.get("required_targets") or [],
        "ma_errors": p.get("ma_errors") or {},
    }
    if replay is None:
        from team_replay.datasets.historical import historical_case, is_historical

        legacy = [case for case in job.get("replay_cases") or []
                  if not is_historical(case)
                  and (case.get("provenance", {}).get("source_runtime") or {}).get("type") == "managed-agents"
                  and (case.get("provenance", {}).get("session_snapshot") or {}).get("turns")]
        if legacy:
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                converted = await history.branch(conn, task.task_id, "historical_cases")
            if converted is None:
                from .model import model_for

                llm = await model_for(services, task.tenant_id, p["config"].get("model", {}))
                converted = {"cases": {}, "errors": {}}
                for case in legacy:
                    provenance = case["provenance"]
                    source = {**provenance["session_snapshot"], "runtime": provenance["source_runtime"]}
                    try:
                        fixed = await historical_case(llm, source, p["skill_name"], case_id=case["case_id"],
                                                      methodology_id=provenance.get("methodology_id", ""))
                    except ValueError as exc:
                        converted["errors"][case["case_id"]] = str(exc)
                    else:
                        fixed["provenance"] = {**provenance, **fixed["provenance"]}
                        converted["cases"][case["case_id"]] = fixed
                async with services.tx.tenant_tx(task.tenant_id) as conn:
                    await services.tasks.require_current(conn, task)
                    await history.save_branch(conn, tenant_id=task.tenant_id, command_id=task.task_id,
                                              key="historical_cases", session_ids=[], result=converted)
            job["replay_cases"] = [converted["cases"].get(case["case_id"], case) for case in job["replay_cases"]]
            job["ma_errors"].update(converted["errors"])
    from team_replay.preparation import prepare_cases
    prepared = await prepare_cases(task, services, job.get("replay_cases") or [], p["skill_name"],
                                   records=job["ma_records"])
    if prepared is not None:
        job.update(replay_cases=prepared["cases"], ma_records=prepared["ma_records"],
                   ma_errors={**job["ma_errors"], **prepared["ma_errors"]}, input_recoveries=prepared["recoveries"])
    # The injected validator is retained for embedders. Production strategy work
    # goes through the shared LLM client and is checkpointed before any execution.
    assessment = None
    if replay is None:
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            assessment = (await history.branch(conn, task.task_id, "replay_assessment")
                          or await history.branch(conn, task.task_id, "assessment"))
        if (assessment is None or assessment.get("method") not in REPLAY_METHODS
                or (p.get("validation_method") == "full_ab" and assessment.get("method") != "full_ab")):
            requested = p.get("validation_method", "auto")
            if requested not in METHODS:
                requested = "auto"
            if requested == "full_ab" or (requested == "candidate_execution" and not job.get("replay_cases")) or (
                assessment is not None and requested == "auto"
            ):
                assessment = {
                    "method": "full_ab" if requested == "auto" else requested,
                    "verdict": "inconclusive", "reason": "按可用输入执行回放验证",
                    "scope": "回放用例验证", "evidence_refs": [], "issues": [], "source": "policy",
                }
            else:
                from .model import model_for
                client = await model_for(services, task.tenant_id, p["config"].get("model", {}))
                assessment = await assess(
                    job, evidence=p.get("evidence") or [], requested_method=requested,
                    client=client,
                    timeout_seconds=SkillsModuleConfig(p["config_revision"], p["config"]).get(
                        "assessment_timeout_seconds",
                    ),
                )
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.tasks.require_current(conn, task)
                await history.save_branch(conn, tenant_id=task.tenant_id, command_id=task.task_id,
                                          key="replay_assessment", session_ids=[], result=assessment)
        job.update(validation_method=assessment["method"], validation_scope=assessment["scope"],
                   assessment=assessment)
        if assessment["method"] == "candidate_execution" and job.get("replay_cases"):
            cases = [c for c in job["replay_cases"] if c["case_id"] == assessment["case_id"]]
            selected = dict(cases[0])
            selected["checks"] = [r for r in selected["checks"] if r["id"] in assessment["check_ids"]]
            job["validation_scope_kind"] = (
                "complete_task" if len(selected["checks"]) == len(cases[0]["checks"]) else "stage"
            )
            job["replay_cases"] = [selected]
            job["required_targets"] = []
            job["runtime_validation_policy"] = {}
    replay_history = ReplayRepository(services.tx)
    replay_input = {
        "job": job, "baseline_hash": stable_hash(job["current_skill"]),
        "candidate_hash": p["tree_sha256"], "dataset_hash": stable_hash(job.get("replay_cases", [])),
    }
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        await replay_history.accept(
            conn, tenant_id=task.tenant_id, domain="skill", run_id=task.task_id,
            subject_id=p["skill_name"], request={"validation_command": task.task_id}, payload=replay_input,
        )
    if replay is not None:
        evaluation = await replay(job, SkillsModuleConfig(p["config_revision"], p["config"]))
    else:
        from team_replay.historical import POLL_SECONDS, HistoricalReplayPending

        try:
            evaluation = {"assessment": assessment, "validation_scope": job["validation_scope"],
                          **await evaluate_fixed_job(job, task, services)}
        except HistoricalReplayPending:
            return HandlerResult.defer("ma_replay_waiting", backoff_seconds=POLL_SECONDS)
    verdict = str(evaluation.get("verdict") or "inconclusive")
    if verdict not in {"accept", "reject", "inconclusive"}:
        raise ValueError("central validator returned an invalid verdict")
    runtime_ok = assessment_gate(evaluation)
    if p["mode"] != "evaluate" or p.get("validation_method") == "full_ab":
        runtime_ok = full_ab_passed(evaluation)
    if p["detail"].get("selected_methodology_ids"):
        winner = (evaluation.get("comparison") or {}).get("winner")
        runtime_ok = runtime_ok and evaluation.get("validation_method") == "full_ab" and winner == "candidate"
        if winner in {None, "inconclusive", "mixed"}:
            verdict = "inconclusive"
    if not static["passed"] or (assessment and assessment["verdict"] == "reject"):
        verdict = "reject"
    elif not runtime_ok and verdict == "accept":
        verdict = "inconclusive"
    evaluation = {
        "status": "evaluated", "candidate_revision": p["revision"],
        "recommended_publish": verdict == "accept",
        "replay": {**evaluation, "verdict": verdict},
        "static_validation": static,
        "validation_method": evaluation.get("validation_method", "full_ab"),
    }
    await refresh_validation_head(services, p["skill_name"])
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        head = await SkillLibraryRepository(services.tx).lock_evolution_head(conn, p["skill_name"])
        stale = await release_stale_validation(conn, repo, task, p, head)
        if stale:
            await history.finish(conn, task.task_id, stale)
            await replay_history.finish(conn, "skill", task.task_id, evaluation)
            return HandlerResult.succeed(task.task_id)
        item = await repo.record_verdict(
            conn, tenant_id=task.tenant_id, candidate_id=p["candidate_id"], revision=p["revision"],
            verdict=verdict, evaluation=evaluation, task_id=task.task_id,
        )
        result = {"status": "stale"} if item is None else {"status": "evaluated", "evaluation": evaluation}
        if item is not None and p["mode"] != "evaluate":
            publish = static["passed"] and runtime_ok and verdict == "accept" and not hands_off
            if publish:
                result = await publish_candidate(conn, task, services, p, item, bundle, verdict)
            elif verdict == "reject":
                result = {"status": "rejected", "accepted": False, "mode": p["mode"]}
                await repo.transition(
                    conn, tenant_id=task.tenant_id, candidate_id=p["candidate_id"], to_status="rejected",
                    actor=p["actor"], expected_revision=p["revision"], decision=result,
                )
            else:
                result = {"status": "inconclusive", "evaluation": evaluation}
        await history.finish(conn, task.task_id, result)
        await replay_history.finish(conn, "skill", task.task_id, evaluation)
    return HandlerResult.succeed(task.task_id)


async def publish_candidate(conn, task, services, p, item, bundle, verdict):
    """Publish the reviewed Candidate revision with its matching validation."""
    repo = CandidateRepository(services.tx)
    decision = {"mode": p["mode"], "validation_verdict": "not_run" if p["mode"] == "force" else verdict}
    baseline = decode_bundle_payload(p["baseline"]) if p["baseline"] else {}
    replay = (item.get("evaluation") or {}).get("replay") or {}
    lightweight = experience_only(baseline, bundle)
    forced = p["mode"] == "force" and bool(p.get("operator_decision")) and p["actor"] != "evolution"
    if forced:
        decision["operator_decision"] = p["operator_decision"]
    if not (forced or full_ab_passed(replay) or (
        lightweight and replay.get("validation_method") == "experience_only" and verdict == "accept"
    )):
        raise CandidateStateError(REPLAY_REQUIRED)
    mutation_id = f"candidate:{p['candidate_id']}:r{p['revision']}:{task.task_id}"
    commit = await SkillLibraryRepository(services.tx).commit_bundle(
        conn, tenant_id=task.tenant_id, name=p["skill_name"], bundle=bundle,
        mutation_id=mutation_id, limits=SkillsModuleConfig(p["config_revision"], p["config"]).bundle_limits,
        actor=p["actor"], source="candidate-review", base_version=p["base_version"],
        metadata={"candidate_id": p["candidate_id"], "revision": p["revision"],
                  "publication_target": p.get("publication_target"),
                  "validation_method": "operator_override" if forced else replay["validation_method"],
                  **({"operator_replay_skipped": True, "operator_decision": p["operator_decision"],
                      "validation_verdict": "not_run"} if forced else {}),
                  "publish_mode": p["mode"], "validation_verdict": "not_run" if forced else verdict,
                  "user_modified": bool(item["detail"].get("user_modified")) or any(
                      e["kind"] == "revised" and e["actor"] not in {
                          "evolution", "experience-distillation", BASELINE_FUSION_ACTOR,
                      }
                      for e in await repo.events(conn, p["candidate_id"])
                  )},
    )
    result = {**commit.to_response(), "status": commit.status, "accepted": True, **decision}
    await repo.transition(
        conn, tenant_id=task.tenant_id, candidate_id=p["candidate_id"],
        to_status="validating" if commit.status == "accepted" else "published",
        actor=p["actor"], expected_revision=p["revision"], decision=result,
        published_version=commit.version if commit.status != "accepted" else None,
        validate_task_id=result.get("job_id", task.task_id), mutation_id=mutation_id,
    )
    return result


async def evaluate_fixed_job(job, task, services):
    """Production validator uses the fixed adapter and common Engine."""
    from team_replay.adapters.guard import GuardedFactory
    from team_replay.contracts import ReplayContractError
    from team_replay.gateway import HostReplayGateway
    from team_replay.integration import host_for

    from .validation import TrueReplayValidator

    if not job.get("replay_cases"):
        return {"verdict": "inconclusive", "reason": "No eligible Case for execution",
                "validation_method": job.get("validation_method", "full_ab"),
                "comparison": {"winner": "inconclusive", "basis": "no_eligible_cases",
                               "excluded_case_ids": job.get("excluded_methodology_cases") or []}}
    failures = [job["ma_errors"][c["case_id"]] for c in job["replay_cases"] if c["case_id"] in job.get("ma_errors", {})]
    if len(failures) == len(job["replay_cases"]):
        return {"verdict": "inconclusive", "reason": "; ".join(failures),
                "validation_method": job.get("validation_method", "full_ab"),
                "comparison": {"winner": "inconclusive", "basis": "case_preparation_blocked"},
                "basic_validation": {"status": "blocked"}, "candidate_completed": 0}
    slot = None
    owner = f"{task.owner_id}:{task.task_id}:{task.fence}"
    try:
        host = await host_for({
            "config": job["replay_config"]["config"], "adapter": job["replay_adapter"],
            "ma_records": job.get("ma_records") or {},
        }, services, task.tenant_id, task=task)
        factory = host.resolve_replay_factory("", {})
        while slot is None:
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.tasks.require_current(conn, task)
                for index in range(int(job["replay_config"]["config"].get("concurrency", 2))):
                    key = f"replay:slot:{index}"
                    fence = await services.leases.acquire(
                        conn, tenant_id=task.tenant_id, resource_key=key, owner_id=owner, lease_seconds=60,
                    )
                    if fence is not None:
                        slot = (key, fence)
                        break
            if slot is None:
                # Capacity waiting must not exhaust the transient-error retry cap.
                await asyncio.sleep(5)
        guarded = GuardedFactory(factory, task, services, slot, owner)
        class ValidationHost:
            def resolve_replay_factory(self, runtime_type, source_session):
                return guarded
            def judge_harness(self):
                return host.judge_harness()
        validator = TrueReplayValidator(HostReplayGateway(
            ValidationHost(), services.extras.get("replay_judge"), services.extras.get("replay_feedback"),
        ))
        repo = ReplayRepository(services.tx)
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            cached = await repo.cases(conn, "skill", task.task_id)
            cached = {**(await repo.reusable_candidate_cases(conn, job)), **cached}

        async def checkpoint(case, result):
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.tasks.require_current(conn, task)
                await repo.save_case(
                    conn, tenant_id=task.tenant_id, domain="skill", run_id=task.task_id,
                    case=case, result=result,
                )

        work = asyncio.create_task(validator(
            job, job["replay_config"]["config"], cached=cached, on_case=checkpoint, execution_id=task.task_id,
        ))
        try:
            while not work.done():
                await asyncio.wait({work}, timeout=15)
                if work.done():
                    break
                async with services.tx.tenant_tx(task.tenant_id) as conn:
                    await services.tasks.require_current(conn, task)
                    if not await services.leases.heartbeat(
                        conn, tenant_id=task.tenant_id, resource_key=slot[0],
                        owner_id=owner, fence=slot[1], lease_seconds=60,
                    ):
                        raise RuntimeError("Candidate Replay resource lease lost")
            return work.result()
        finally:
            if not work.done():
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
    except (ValueError, ReplayContractError):
        return {"verdict": "inconclusive", "accepted": False, "reason": "Replay input or adapter unavailable",
                "runtime_gate": {"status": "inconclusive"}}
    finally:
        if slot is not None:
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.leases.release(
                    conn, tenant_id=task.tenant_id, resource_key=slot[0], owner_id=owner, fence=slot[1],
                )
