"""Public candidate gate and finalization for a cloud-native Skill command."""
from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.library.bundle import decode_bundle_payload, diff_skill_bundles, encode_bundle_payload
from team_skills.library.publication_policy import REPLAY_REQUIRED, full_ab_passed

from .generated_boilerplate import clean_generated_bundle
from .reset import retire_cloud_baseline


async def guard(conn, tx, task, request):
    metadata = request["metadata"]
    if not metadata.get("candidate_id"):
        return
    item = await CandidateRepository(tx).require(conn, metadata["candidate_id"], for_update=True)
    if (item["revision"] != metadata["revision"] or item["status"] != "validating"
            or item["validate_task_id"] != task.task_id):
        raise CandidateStateError("Cloud publication Candidate changed; preserve the pending proposal")
    plan = item["detail"].get("routing_merge") or {}
    if plan.get("connection_id") or metadata.get("ma_routing_merge"):
        from .consolidation import check_source_drafts
        if metadata.get("ma_routing_merge") != plan or plan.get("connection_id") != task.subject_id:
            raise CandidateStateError("方舟归并计划已变化")
        await check_source_drafts(conn, tx, plan, task.tenant_id)
    if metadata.get("publish_mode") in {"confirm", "force"}:
        if (request.get("source") == "candidate-review" and request.get("actor") != "evolution"
                and metadata.get("operator_replay_skipped") is True and metadata.get("operator_decision")
                and (item.get("decision") or {}).get("mode") == metadata["publish_mode"]):
            return
        raise CandidateStateError(REPLAY_REQUIRED)
    replay = (item["evaluation"] or {}).get("replay") or {}
    evaluation = item.get("evaluation") or {}
    if full_ab_passed(replay):
        return
    if (not plan.get("connection_id") and metadata.get("validation_method") == "experience_only"
            and replay.get("validation_method") == "experience_only"
            and replay.get("verdict") == "accept"
            and (evaluation.get("static_validation") or {}).get("passed") is True):
        return
    raise CandidateStateError(REPLAY_REQUIRED)


async def finalize(conn, tx, task, request, result, binding):
    metadata = request["metadata"]
    await guard(conn, tx, task, request)
    if request.get("source") == "experience-review":
        return
    if request.get("source") == "operator-release" and metadata.get("generated_boilerplate_cleanup"):
        await _carry_cleanup_forward(conn, tx, task, request, result, binding)
        return
    boundary = await conn.fetchval("SELECT clock_timestamp()")
    binding["evolution_reset_at"] = boundary.isoformat()
    if metadata.get("candidate_id"):
        if metadata.get("ma_routing_merge"):
            from .consolidation import archive_sources
            item = await CandidateRepository(tx).require(conn, metadata["candidate_id"])
            await archive_sources(conn, tx, task.tenant_id, item, request["actor"])
        decision = {**result, **{key: metadata[key] for key in (
            "review_overridden", "validation_overridden", "validation_verdict", "operator_decision", "publication",
        )
                                if key in metadata}}
        if metadata.get("publish_mode"):
            decision["mode"] = metadata["publish_mode"]
        await CandidateRepository(tx).transition(
            conn, tenant_id=task.tenant_id, candidate_id=metadata["candidate_id"], to_status="published",
            actor=request["actor"], expected_revision=metadata["revision"], decision=decision,
            published_version=result["version"], mutation_id=request["mutation_id"],
        )
    else:
        await retire_cloud_baseline(conn, tx, tenant_id=task.tenant_id, name=request["name"], item=binding)


async def _carry_cleanup_forward(conn, tx, task, request, result, binding):
    """Keep the pending proposal and its evidence on a boilerplate-only release."""
    from team_skills.config import load_skills_config
    from team_skills.evolution.rebase import same_identity
    from teamEvolver.config_runtime import ConfigRepository

    repo = CandidateRepository(tx)
    item = await repo.live_for_skill(conn, request["name"])
    if item is None:
        return
    item = await repo.require(conn, item["candidate_id"], for_update=True)
    identity = {"backend": "managed-agents", "skill_id": binding["id"], "connection_id": task.subject_id}
    if (item["status"] != "open" or item["base_version"] != request["base_version"]
            or not same_identity(item, identity)):
        return  # A concurrent revision can still use the ordinary baseline fusion path.
    latest = decode_bundle_payload(request["bundle"])
    draft = clean_generated_bundle(await repo.read_bundle(conn, item["candidate_id"]))
    config = await load_skills_config(ConfigRepository(tx), conn)
    await repo.rebase(
        conn, tenant_id=task.tenant_id, item=item, bundle=draft, limits=config.bundle_limits,
        base_version=result["version"], detail={
            "baseline_bundle": encode_bundle_payload(latest),
            "baseline_identity": {**identity, "version": result["version"]},
            "baseline_fusion": {"previous_version": item["base_version"], "version": result["version"],
                                "previous_revision": item["revision"]},
            "bundle_diff": diff_skill_bundles(latest, draft),
            "static_validation": {}, "replay_preparation": {},
        },
    )


async def failed(conn, tx, task, request, code):
    metadata = request["metadata"]
    if not metadata.get("candidate_id"):
        return
    repo = CandidateRepository(tx)
    item = await repo.require(conn, metadata["candidate_id"], for_update=True)
    if item["status"] == "validating" and item["validate_task_id"] == task.task_id:
        await repo.transition(
            conn, tenant_id=task.tenant_id, candidate_id=item["candidate_id"], to_status="open",
            actor=request["actor"], expected_revision=item["revision"],
            decision={"status": "cloud_publish_failed", "accepted": False, "reason": code,
                      "job_id": task.task_id},
        )
