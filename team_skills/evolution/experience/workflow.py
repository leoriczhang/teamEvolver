"""Run automatic and operator-requested experience jobs independently of Skill planning."""

from __future__ import annotations

import asyncio
import logging

from openai import APIError

from session_ingestion.schemas import session_payload_hash
from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.commands import load_command
from team_skills.config import SkillsModuleConfig
from team_skills.evolution.experience.distillation import ADMISSION_VERSION, distill_selected
from team_skills.evolution.experience.staging import stage_distilled_experience
from team_skills.evolution.kernel.enums import NO_SKILL_KEY
from team_skills.evolution.methodology import MethodologyOutputError
from team_skills.evolution.model import model_for
from team_skills.evolution.rebase import current_baseline
from team_skills.evolution.repository import EvolutionRepository, digest
from team_skills.evolution.session_processing import groups, load_sessions
from team_skills.library.publication_policy import experience_path
from team_skills.library.repository import (
    SkillLibraryError,
    SkillLibraryRepository,
    SkillMutationConflict,
    SkillNotFound,
)
from team_skills.library.store import snapshot
from teamEvolver.managed_agents import MAError
from teamEvolver.runtime import HandlerResult

logger = logging.getLogger(__name__)
_RETRY = {"baseline_changed", "baseline_unavailable", "publication_in_progress", "candidate_changed",
          "merge_conflict", "consolidation_deferred"}


async def run_experience(task, services):
    command = await load_command(task, services)
    if command["result"] is not None:
        return HandlerResult.succeed(task.task_id)
    payload = command["payload"]
    if payload.get("operation") == "automatic":
        return await _run_automatic(task, services, command)
    config = SkillsModuleConfig(payload["config_revision"], payload["config"])
    tx = services.tx
    name = payload["target_skill"]
    notes = payload.get("notes", [])
    library = SkillLibraryRepository(tx)
    result = {"status": "skill_unavailable"}
    try:
        async with tx.tenant_tx(task.tenant_id) as conn:
            head, published = await library.read_current_bundle(conn, name)
            if payload.get("connection_id") and head.get("connection_id") != payload["connection_id"]:
                raise SkillNotFound("Skill not found on the selected connection")
            if payload.get("team_target") and head.get("backend") == "managed-agents":
                raise SkillNotFound("Selected Skill is not in the team library")
    except (SkillNotFound, SkillMutationConflict):
        published = None
    else:
        if "notes" not in payload:
            sessions = []
            for source in payload["sources"]:
                raw = await asyncio.to_thread(services.extras["session_payloads"].get_session, source["content_ref"])
                if session_payload_hash(raw) != source["content_hash"]:
                    raise ValueError("Session content hash changed after acceptance")
                sessions.append({**raw, "session_id": source["session_id"]})
            llm = await model_for(services, task.tenant_id, config.get("model", {}))
            history = EvolutionRepository(tx)

            async def checkpoint(key, extract):
                branch_key = f"experience-window:{ADMISSION_VERSION}:{key}"
                async with tx.tenant_tx(task.tenant_id) as conn:
                    saved = await history.branch(conn, task.task_id, branch_key)
                if saved is not None:
                    return saved["notes"]
                window_notes = await extract()
                async with tx.tenant_tx(task.tenant_id) as conn:
                    await services.tasks.require_current(conn, task)
                    await history.save_branch(
                        conn, tenant_id=task.tenant_id, command_id=task.task_id, key=branch_key,
                        session_ids=sorted({s["session_id"] for n in window_notes for s in n["sources"]}),
                        result={"notes": window_notes},
                    )
                return window_notes

            reader = services.extras.get("ma_current_skill_prompt")
            current_prompt = await reader(task.tenant_id, head) if reader else {}
            notes = await distill_selected(
                llm, name=name, sessions=sessions, published=published, checkpoint=checkpoint,
                **({"current_ma_prompt": current_prompt} if current_prompt else {}),
            )
    if published is not None and (notes or payload.get("normalize_paths") or payload.get("merge_topics")):
        cloud = snapshot(tx)
        if cloud and cloud.managed(name):
            try:
                await cloud.provider.refresh(cloud, name)
            except (MAError, SkillLibraryError):
                published = None
                result = {"status": "baseline_unavailable"}
        if published is not None:
            try:
                candidate, status, _, incorporated, _ = await stage_distilled_experience(
                    task, services, library=library, head=head, published=published, notes=notes,
                    limits=config.bundle_limits,
                    actor="experience-distillation" if payload.get("merge_topics") else payload["actor"],
                    config=config,
                    topics_only=bool(payload.get("merge_topics")),
                    candidate_id=payload.get("candidate_id", ""),
                )
                result = {"status": status, **({"candidate_id": candidate["candidate_id"]} if candidate else {})}
                if incorporated:
                    result["incorporated"] = incorporated
            except CandidateStateError:
                result = {"status": "merge_conflict"}
            except MethodologyOutputError:
                result = {"status": "consolidation_deferred"}
    elif published is not None:
        result = {"status": "no_new_experience"}
    if payload.get("candidate_id") and result["status"] in {
        "baseline_changed", "baseline_unavailable", "candidate_changed", "consolidation_deferred",
        "publication_in_progress", "merge_conflict",
    }:
        return HandlerResult.retry("topic_merge_deferred", backoff_seconds=120)
    async with tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        await EvolutionRepository(tx).finish(
            conn, task.task_id, {**result, "notes": notes, "requires_scope_review": True},
        )
    return HandlerResult.succeed(task.task_id)


async def _run_automatic(task, services, command):
    payload = command["payload"]
    config = SkillsModuleConfig(payload["config_revision"], payload["config"])
    tx, tenant = services.tx, task.tenant_id
    repo, library = EvolutionRepository(tx), SkillLibraryRepository(tx)
    async with tx.tenant_tx(tenant) as conn:
        await services.tasks.require_current(conn, task)
    sessions = await load_sessions(payload["sources"], services.extras["session_payloads"])
    retry_skills = {source["session_id"]: set(source["experience_retry_skills"])
                    for source in payload["sources"] if source.get("experience_retry_skills")}
    grouped = {
        name: [s for s in group if s["session_id"] not in retry_skills or name in retry_skills[s["session_id"]]]
        for name, group in groups(sessions).items()
    }
    outcomes = {}

    for name, group in grouped.items():
        if name == NO_SKILL_KEY or not group:
            continue
        async with tx.tenant_tx(tenant) as conn:
            await services.tasks.require_current(conn, task)
            saved = await repo.branch(conn, task.task_id, name)
        if saved:
            outcomes[name] = saved["experience"]
            continue
        try:
            outcome = await _stage_group(task, services, repo, library, config, name, group)
        except (APIError, MethodologyOutputError, TimeoutError) as exc:
            logger.warning("Automatic experience extraction failed for %s (%s)", name, type(exc).__name__)
            outcomes[name] = {"status": "extraction_failed"}
            continue
        outcomes[name] = outcome
        if outcome["status"] in _RETRY:
            continue
        async with tx.tenant_tx(tenant) as conn:
            await services.tasks.require_current(conn, task)
            await repo.save_branch(
                conn, tenant_id=tenant, command_id=task.task_id, key=name,
                session_ids=[s["session_id"] for s in group], result={"experience": outcome},
            )

    incomplete = _RETRY | {"extraction_failed"}
    blocked = {s["session_id"] for name, group in grouped.items()
               if outcomes.get(name, {}).get("status") in incomplete for s in group}
    async with tx.tenant_tx(tenant) as conn:
        await services.tasks.require_current(conn, task)
        await repo.consume_experience_sessions(
            conn, tenant_id=tenant, command_id=task.task_id,
            sessions=[s for s in payload["sources"] if s["session_id"] not in blocked],
        )
        if not blocked:
            await repo.finish(conn, task.task_id, {"status": "completed", "skills": outcomes})
    if blocked:
        return HandlerResult.retry("experience_incomplete", backoff_seconds=120)
    return HandlerResult.succeed(task.task_id)


async def _stage_group(task, services, repo, library, config, name, group):
    tx, tenant = services.tx, task.tenant_id
    key = f"__experience__:{name}"
    saved = None
    try:
        async with tx.tenant_tx(tenant) as conn:
            saved = await repo.branch(conn, task.task_id, key)
            head, published = await library.read_current_bundle(conn, name)
            candidates = CandidateRepository(tx)
            live = await candidates.live_for_skill(conn, name)
            working = (await candidates.read_bundle(conn, live["candidate_id"])
                       if live and current_baseline(live, head) else published)
    except (SkillNotFound, SkillMutationConflict):
        return {"status": "baseline_unavailable" if saved else "skill_unavailable"}
    connection = head.get("connection_id", "")
    identity = [head.get("backend"), head.get("skill_id"), connection, head["version"],
                str(head.get("evolution_reset_at") or "")]
    if saved and saved.get("identity") != identity:
        # Never restage notes grounded in another Skill or before a reset.
        return {"status": "draft_retained"}
    # Historical evidence can teach a method across Skill versions. Check it against
    # today's bundle without treating it as a measurement of today's baseline.
    group = [s for s in group if not connection or (s.get("runtime") or {}).get("connection_id") == connection
             or (s.get("runtime_context") or {}).get("connection_id") == connection]
    if not group:
        return {"status": "source_connection_mismatch"}
    if saved is None:
        context = {**published, **{p: body for p, body in working.items() if experience_path(p)}}
        reader = services.extras.get("ma_current_skill_prompt")
        current_prompt = await reader(tenant, head) if reader else {}

        async def checkpoint(window, extract):
            window_key = "experience-auto-window:" + digest([name, identity, window])
            async with tx.tenant_tx(tenant) as conn:
                await services.tasks.require_current(conn, task)
                cached = await repo.branch(conn, task.task_id, window_key)
            if cached is not None:
                return cached["notes"]
            rows = await extract()
            async with tx.tenant_tx(tenant) as conn:
                await services.tasks.require_current(conn, task)
                await repo.save_branch(
                    conn, tenant_id=tenant, command_id=task.task_id, key=window_key,
                    session_ids=sorted({ref["session_id"] for row in rows for ref in row["sources"]}),
                    result={"notes": rows},
                )
            return rows

        async with asyncio.timeout(1800):
            notes = await services.extras["skill_experience_distiller"](
                name=name, sessions=group, published=context, config=config, checkpoint=checkpoint,
                **({"current_ma_prompt": current_prompt} if current_prompt else {}),
            )
        async with tx.tenant_tx(tenant) as conn:
            await services.tasks.require_current(conn, task)
            await repo.save_branch(
                conn, tenant_id=tenant, command_id=task.task_id, key=key,
                session_ids=[s["session_id"] for s in group],
                result={"notes": notes, "identity": identity, "connection_id": connection,
                        "requires_scope_review": True},
            )
    else:
        notes = saved["notes"]
    if not notes:
        return {"status": "no_new_experience"}
    cloud = snapshot(tx)
    try:
        if cloud and cloud.managed(name):
            await cloud.provider.refresh(cloud, name)
    except (MAError, SkillLibraryError):
        return {"status": "baseline_unavailable"}
    try:
        candidate, status, _, incorporated, _ = await stage_distilled_experience(
            task, services, library=library, head=head, published=published, notes=notes,
            limits=config.bundle_limits, actor="experience-distillation", config=config,
        )
    except CandidateStateError:
        return {"status": "merge_conflict"}
    except MethodologyOutputError:
        return {"status": "consolidation_deferred"}
    return {"status": status, **({"candidate_id": candidate["candidate_id"]} if candidate else {}),
            **({"incorporated": incorporated} if incorporated else {})}
