"""Candidate command acceptance and the fenced central validation/publish flow."""
from __future__ import annotations

import asyncio

from team_replay._util import stable_hash
from team_replay.adapters.repository import ReplayAdapterRepository
from team_replay.config import load_replay_config
from team_replay.datasets.candidate_selection import freeze_candidate_cases
from team_replay.datasets.repository import DatasetNotFound, DatasetRepository
from team_replay.repository import ReplayRepository
from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.candidates.static_checks import validate_candidate_bundle
from team_skills.commands import enqueue_command, load_command
from team_skills.config import SkillsModuleConfig
from team_skills.evolution.assessment import METHODS, REPLAY_METHODS, assess, assessment_gate
from team_skills.evolution.history import skill_payload
from team_skills.evolution.publication_records import candidate_publication
from team_skills.evolution.rebase import current_baseline, rebase_candidate
from team_skills.evolution.repository import EvolutionRepository, digest, lock_key
from team_skills.evolution.source_datasets import (
    request_source_dataset,
    source_evaluation_inputs,
    validation_connections,
)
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


async def validation_evidence(conn, tx, item):
    repo = EvolutionRepository(tx)
    evidence = await repo.evidence(conn, item["skill_name"], limit=8)
    plan = item["detail"].get("routing_merge") or {}
    if plan.get("connection_id") and (ids := item["detail"].get("session_ids")):
        sources = [e for row in plan["sources"]
                   for e in await repo.evidence(conn, row["name"], limit=8, session_ids=ids)]
        evidence = list({e["session_id"]: e for e in [*sources, *evidence]}.values())[:8]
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
                            mode: str = "evaluate", validation_method: str = "auto",
                            confirmation_reason: str = "", release_inputs=None) -> dict:
    if mode not in {"evaluate", "auto", "confirm", "force"}:
        raise SkillLibraryError("mode must be evaluate, auto or confirm")
    confirmation = mode in {"confirm", "force"}
    if confirmation and (actor == "evolution" or revision is None):
        raise SkillLibraryError("Publication confirmation requires an operator and the reviewed revision")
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
    if confirmation_reason:
        request["confirmation_reason"] = confirmation_reason
    if requested_method != "auto":
        request["validation_method"] = requested_method
    if release_inputs:
        if mode != "evaluate" or requested_method != "full_ab" or revision is None:
            raise ValueError("A fixed release batch requires full A/B evaluation for an explicit revision")
        request["release_plan_hash"] = release_inputs["replay_sampling"]["release_plan_hash"]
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
    if item["detail"].get("routing_merge"):
        from team_skills.evolution.consolidation import check_source_drafts, check_sources
        await check_sources(conn, services.tx, item)
        if item["detail"]["routing_merge"].get("connection_id"):
            await check_source_drafts(conn, services.tx, item["detail"]["routing_merge"], tenant_id)
    selection = item["detail"].get("change_selection") or {}
    review = item["evaluation"] or {}
    if (confirmation and selection
            and (review.get("candidate_revision") != expected or review.get("status") != "evaluated")):
        raise CandidateStateError("所选改动尚未验证，请先验证当前候选再发布")
    if not current_baseline(item, head):
        if mode != "evaluate" or release_inputs:
            raise CandidateStateError("The Skill has a new version; re-evaluate to merge and review a new revision")
        item = await rebase_candidate(
            conn, services.tx, tenant_id=tenant_id, item=item, head=head, limits=config.bundle_limits,
        )
        expected = request["revision"] = item["revision"]
    cloud = snapshot(services.tx)
    plan = item["detail"].get("routing_merge") or {}
    publication_target = None
    if plan.get("connection_id") and mode != "evaluate":
        publication_target = {"connection_id": plan["connection_id"], "agent_ids": sorted({
            member for ref in [plan["target_ref"], *plan["sources"]] for member in ref["member_versions"]
        }), "source_session_ids": item["detail"].get("session_ids") or []}
    elif cloud is not None and cloud.connections and mode != "evaluate":
        publication_target = cloud.candidate_target(item["skill_name"], item["detail"])
    bundle = await repo.read_bundle(conn, candidate_id)
    baseline = {}
    if item["base_version"]:
        baseline = (decode_bundle_payload(item["detail"]["baseline_bundle"])
                    if item["detail"].get("baseline_bundle")
                    else await SkillLibraryRepository(services.tx).read_version_bundle(
                        conn, item["skill_name"], item["base_version"], local=True,
                    ))
    lightweight = not plan.get("connection_id") and experience_only(baseline, bundle)
    if mode == "evaluate" and (not lightweight or release_inputs) and (
        lookup := services.extras.get("ma_disabled_replay_connections")
    ):
        disabled = await lookup(conn)
        if blocked := sorted(validation_connections(item) & disabled.keys()):
            raise CandidateStateError("以下连接未开启 MA 回放：" + "、".join(disabled[k] for k in blocked))
    if mode == "auto" and actor == "evolution" and any(
        experience_path(path) and path in bundle for path in changed_paths(baseline, bundle)
    ):
        raise CandidateStateError("Candidates adding experience require a manual publication action")
    if lightweight and mode == "auto":
        review = item.get("evaluation") or {}
        if (review.get("validation_method") != "experience_only"
                or review.get("candidate_revision") != expected or review.get("recommended_publish") is not True):
            raise CandidateStateError("Review the experience diff and run lightweight checks before publication")
    if not lightweight and not confirmation:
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
    if confirmation:
        payload["operator_decision"] = confirmation_reason or "Operator confirmed publication of this revision"
        return await enqueue_validation(conn, services, tenant_id, command_id, request, payload)
    if lightweight and not release_inputs:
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
    if connection_id := plan.get("connection_id"):
        active_connections = {connection_id} & (active_connections if active_connections is not None else {
            connection_id,
        })
    fingerprints = services.extras.get("ma_automatic_fingerprints")
    current_execution = await fingerprints(tenant_id, conn=conn) if fingerprints else None
    source_dataset_id = None if release_inputs else await request_source_dataset(conn, services, tenant_id, item)
    if release_inputs:
        if connection_id and release_inputs["replay_sampling"]["connection_id"] != connection_id:
            raise CandidateStateError("方舟归并必须使用同一连接的回放数据集")
        payload["release_inputs"] = True
        payload["detail"] = {**item["detail"], **release_inputs}
        payload["connection_id"] = release_inputs["replay_sampling"]["connection_id"]
    elif source_dataset_id:
        payload["source_dataset_id"] = source_dataset_id
        try:
            source_head = await DatasetRepository(services.tx).head(conn, source_dataset_id)
        except DatasetNotFound:
            # A newly queued source Dataset will first be saved as revision 1.
            payload["source_dataset_revision"] = 1
        else:
            payload["source_dataset_revision"] = source_head["revision"]
        payload["detail"] = {**item["detail"], "replay_cases": []}
    else:
        payload["detail"] = await freeze_candidate_cases(
            conn, services.tx, tenant_id=tenant_id, candidate_id=candidate_id, skill_name=item["skill_name"],
            detail=item["detail"], seed=command_id, active_ma_connections=active_connections,
            execution_fingerprints=current_execution,
        )
    if not release_inputs and not source_dataset_id and validation_method == "full_ab" and (
        item["detail"].get("selected_methodology_ids")
    ):
        selected = {case["case_id"] for case in payload["detail"].get("replay_cases") or []}
        payload["detail"]["excluded_methodology_cases"] = sorted(
            {case["case_id"] for case in item["detail"].get("replay_cases") or []} - selected
        )
    freeze_ma = services.extras.get("ma_freeze_replay")
    if freeze_ma:
        payload["ma_records"], payload["ma_errors"] = {}, {}
        for case in ([] if release_inputs else payload["detail"].get("replay_cases") or []):
            try:
                payload["ma_records"].update(await freeze_ma(tenant_id, [case], item["skill_name"], conn=conn))
            except ValueError as exc:
                payload["ma_errors"][case["case_id"]] = str(exc)
        required_query = services.extras.get("ma_required_targets")
        required = await required_query(tenant_id, item["skill_name"], conn=conn) if required_query else []
        if connection_id:
            required = [r for r in required if r["connection_id"] == connection_id]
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
    from teamEvolver.prompt_runtime import prompt_context
    with prompt_context(p.get("config", {})):
        return await _run_selected_validation(task, services, p)


async def _run_selected_validation(task, services, p):
    repo = CandidateRepository(services.tx)
    history = EvolutionRepository(services.tx)
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        item = await repo.require(conn, p["candidate_id"])
    if item["revision"] != p["revision"] or item["validate_task_id"] != task.task_id or item["status"] != "validating":
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            await history.finish(conn, task.task_id, {"status": "stale"})
        return HandlerResult.succeed(task.task_id)
    confirmation = p["mode"] in {"confirm", "force"}
    forced = confirmation and bool(p.get("operator_decision")) and p["actor"] != "evolution"
    bundle = decode_bundle_payload(p["bundle"]) if not confirmation or forced else {}
    baseline = decode_bundle_payload(p["baseline"]) if p.get("baseline") else {}
    plan = p["detail"].get("routing_merge") or {}
    lightweight = not plan.get("connection_id") and experience_only(baseline, bundle)
    hands_off = p["actor"] == "evolution" and any(
        experience_path(path) and path in bundle for path in changed_paths(baseline, bundle)
    )
    if not forced and not lightweight and p["mode"] != "evaluate" and (
        confirmation or p.get("validation_method") != "full_ab"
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
    if (lightweight and not p.get("release_inputs")) or forced:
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
                            reason="Confirmed publication package checked",
                        )
                    result = await publish_candidate(conn, task, services, p, item, bundle, verdict,
                                                     static_validation=static)
                elif forced:
                    await repo.transition(
                        conn, tenant_id=task.tenant_id, candidate_id=p["candidate_id"], to_status="open",
                        actor=p["actor"], expected_revision=p["revision"], validate_task_id="",
                        reason="Confirmed publication failed package checks",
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
    if plan.get("connection_id"):
        candidate["ma_routing_merge"] = {
            "connection_id": plan["connection_id"],
            "routes": [{k: r[k] for k in ("skill_id", "version", "member_versions")}
                       for r in [plan["target_ref"], *plan["sources"]] if r["skill_id"]],
        }
    job = {
        **p["detail"], "job_id": p["candidate_id"], "candidate_revision": p["revision"],
        "candidate_skill": candidate, "current_skill": skill_payload(p["skill_name"], baseline),
        "baseline_ref": {"revision": p["base_version"]}, "skill_ids": [p["skill_name"]],
        "replay_config": p.get("replay_config"), "replay_adapter": p.get("replay_adapter"),
        "replay_prompt_hashes": {stage: item["sha256"] for stage, item in
                                 p["config"].get("prompt_snapshot", {}).items() if stage.startswith("replay_")},
        "ma_records": p.get("ma_records") or {}, "required_targets": p.get("required_targets") or [],
        "ma_errors": p.get("ma_errors") or {},
    }
    source_coverage = job["replay_sampling"] if p.get("release_inputs") else None
    if p.get("source_dataset_id"):
        inputs = await source_evaluation_inputs(task, services, p)
        if inputs is None:
            return HandlerResult.defer("candidate_source_dataset_pending", backoff_seconds=15)
        job.update(inputs)
        source_coverage = inputs["replay_sampling"]
    # Frozen source and regression datasets already passed synthesis. Switching
    # their execution baseline to controlled A/B doesn't make them legacy cases.
    if replay is None and source_coverage is None:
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
    from team_replay.preparation import prepare_cases, skill_baseline_policy
    name = p["skill_name"]
    policy = skill_baseline_policy(job["current_skill"], job["candidate_skill"],
                                   versions={name: p["base_version"]},
                                   identities={name: p["detail"].get("baseline_identity") or {}})
    prepared = await prepare_cases(task, services, job.get("replay_cases") or [], p["skill_name"],
                                   records=job["ma_records"], skill_policy=policy)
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
        from team_replay.slots import ReplayCapacityUnavailable

        try:
            evaluation = {"assessment": assessment, "validation_scope": job["validation_scope"],
                          **await evaluate_fixed_job(job, task, services)}
        except ReplayCapacityUnavailable as wait:
            return wait.defer()
        except HistoricalReplayPending:
            return HandlerResult.defer("ma_replay_waiting", backoff_seconds=POLL_SECONDS)
    if source_coverage is not None:
        evaluation["dataset_coverage"] = source_coverage
        if evaluation.get("verdict") == "accept" and (
            source_coverage["source_missing"] or not source_coverage["current_case_count"]
            or not source_coverage["historical_selected"]
        ):
            evaluation.update(verdict="inconclusive", accepted=False, no_regression=False,
                              reason="Candidate source or historical regression coverage is incomplete")
    verdict = str(evaluation.get("verdict") or "inconclusive")
    if verdict not in {"accept", "reject", "inconclusive"}:
        raise ValueError("central validator returned an invalid verdict")
    runtime_ok = assessment_gate(evaluation)
    if p["mode"] != "evaluate" or p.get("validation_method") == "full_ab":
        runtime_ok = full_ab_passed(evaluation)
    if p["detail"].get("selected_methodology_ids"):
        winner = (evaluation.get("comparison") or {}).get("winner")
        runtime_ok = runtime_ok and evaluation.get("validation_method") == "full_ab" and winner == "candidate"
        if verdict != "reject" and winner in {None, "inconclusive", "mixed"}:
            verdict = "inconclusive"
    if not static["passed"] or (assessment and assessment["verdict"] == "reject"):
        verdict = "reject"
    elif not runtime_ok and verdict == "accept":
        verdict = "inconclusive"
    live_check = services.extras.get("ma_check_live_replay_skills")
    if live_check and verdict == "accept" and job["ma_records"]:
        from teamEvolver.managed_agents import MAError

        records = [record for cid, record in job["ma_records"].items() if cid not in job["ma_errors"]]
        targets = {record["connection_id"]: {"versions": record.get("live_skill_versions"),
                                             "bindings": record.get("live_skill_binding_hash")}
                   for record in records}
        try:
            current = bool(targets) and all(pin["versions"] is not None and pin["bindings"]
                                            for pin in targets.values()) and await live_check(
                task.tenant_id, targets,
            )
        except (MAError, ValueError):
            current = False
        if not current:
            verdict = "inconclusive"
            evaluation.update(reason="Online MA Skill versions changed or could not be verified; run replay again",
                              accepted=False)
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
                # Reject this publication attempt, leaving the evaluated
                # revision available for correction or manual confirmation.
                result = {"status": "rejected", "accepted": False, "mode": p["mode"], "evaluation": evaluation}
            else:
                result = {"status": "inconclusive", "evaluation": evaluation}
        await history.finish(conn, task.task_id, result)
        await replay_history.finish(conn, "skill", task.task_id, evaluation)
    return HandlerResult.succeed(task.task_id)


async def publish_candidate(conn, task, services, p, item, bundle, verdict, *, static_validation=None):
    """Publish the reviewed Candidate revision with its matching validation."""
    repo = CandidateRepository(services.tx)
    decision = {"mode": p["mode"]}
    baseline = decode_bundle_payload(p["baseline"]) if p["baseline"] else {}
    replay = (item.get("evaluation") or {}).get("replay") or {}
    plan = item["detail"].get("routing_merge") or {}
    lightweight = not plan.get("connection_id") and experience_only(baseline, bundle)
    forced = p["mode"] in {"confirm", "force"} and bool(p.get("operator_decision")) and p["actor"] != "evolution"
    # Old callers keep their response shape. New confirmation records use the
    # actual Checklist state instead of a synthetic validation verdict.
    if not forced or p["mode"] == "force":
        decision["validation_verdict"] = "not_run" if forced else verdict
    if forced:
        decision["operator_decision"] = p["operator_decision"]
    if not (forced or full_ab_passed(replay) or (
        lightweight and replay.get("validation_method") == "experience_only" and verdict == "accept"
    )):
        raise CandidateStateError(REPLAY_REQUIRED)
    events = await repo.events(conn, p["candidate_id"])
    publication = await candidate_publication(
        conn, services.tx, item, events, actor=p["actor"], confirmed=forced,
        reason=p.get("confirmation_reason", ""), current_run="" if forced or lightweight else task.task_id,
    )
    if static_validation is not None:
        publication["static_check_passed"] = static_validation["passed"]
    if lightweight and publication["verification"] in {"not_run", "unrecorded"} and (
        static_validation or {}
    ).get("passed") is True:
        publication["verification"] = "experience_checked"
    decision["publication"] = publication
    mutation_id = f"candidate:{p['candidate_id']}:r{p['revision']}:{task.task_id}"
    routing_metadata = {}
    if plan.get("connection_id"):
        from team_skills.evolution.consolidation import check_sources
        await check_sources(conn, services.tx, item)
    elif plan:
        from team_skills.evolution.consolidation import retire_sources
        routing_metadata["routing_decision"] = await retire_sources(
            conn, services.tx, task.tenant_id, item, p["actor"], mutation_id)
    commit = await SkillLibraryRepository(services.tx).commit_bundle(
        conn, tenant_id=task.tenant_id, name=p["skill_name"], bundle=bundle,
        mutation_id=mutation_id, limits=SkillsModuleConfig(p["config_revision"], p["config"]).bundle_limits,
        actor=p["actor"], source="candidate-review", base_version=p["base_version"],
        metadata={**routing_metadata, "candidate_id": p["candidate_id"], "revision": p["revision"],
                  "publication_target": p.get("publication_target"),
                  **({"ma_routing_merge": plan} if plan.get("connection_id") else {}),
                  "validation_method": "operator_override" if forced else replay["validation_method"],
                  **({"operator_replay_skipped": True, "operator_decision": p["operator_decision"]}
                     if forced else {}),
                  **({"validation_verdict": decision["validation_verdict"]}
                     if "validation_verdict" in decision else {}),
                  "publish_mode": p["mode"],
                  "publication": publication, "user_modified": publication["origin"] != "te_original"},
    )
    result = {**commit.to_response(), "status": commit.status, "accepted": True, **decision}
    if plan.get("connection_id") and commit.status != "accepted":
        raise CandidateStateError("方舟归并未进入云端发布，未更改团队目录")
    if routing_metadata and commit.status == "accepted":
        raise CandidateStateError("归并目标已切换到云端绑定；未变更团队目录")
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
    from team_replay.contracts import ReplayContractError
    from team_replay.slots import execute_with_replay_lease, replay_slot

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
    try:
        async with replay_slot(task, services) as (slot, owner):
            return await execute_with_replay_lease(task, services, slot, owner, _execute_fixed_replay(
                job, task, services, slot, owner,
            ))
    except (ValueError, ReplayContractError):
        return {"verdict": "inconclusive", "accepted": False, "reason": "Replay input or adapter unavailable",
                "runtime_gate": {"status": "inconclusive"}}


async def _execute_fixed_replay(job, task, services, slot, owner):
    from team_replay.adapters.guard import GuardedFactory
    from team_replay.gateway import HostReplayGateway
    from team_replay.integration import host_for

    from .validation import TrueReplayValidator

    host = await host_for({
        "config": job["replay_config"]["config"], "adapter": job["replay_adapter"],
        "ma_records": job.get("ma_records") or {},
    }, services, task.tenant_id, task=task)
    factory = host.resolve_replay_factory("", {})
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

    return await validator(
        job, job["replay_config"]["config"], cached=cached, on_case=checkpoint, execution_id=task.task_id,
    )
