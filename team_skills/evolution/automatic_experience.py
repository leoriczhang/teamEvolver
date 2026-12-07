"""Extract and stage experiences without running the formal Skill planner."""

import asyncio
import logging

from openai import APIError

from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.config import SkillsModuleConfig
from team_skills.evolution.experience_staging import stage_distilled_experience
from team_skills.evolution.kernel.enums import NO_SKILL_KEY
from team_skills.evolution.methodology import MethodologyOutputError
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


async def run_automatic_experience(task, services, command):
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
