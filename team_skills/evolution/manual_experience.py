"""Turn operator-selected Sessions into reviewable reference notes."""
from __future__ import annotations

import asyncio

from session_ingestion.schemas import session_payload_hash
from team_skills.candidates.repository import CandidateStateError
from team_skills.config import SkillsModuleConfig
from team_skills.evolution.automatic_experience import run_automatic_experience
from team_skills.evolution.candidate_pipeline import load_command
from team_skills.evolution.experience import distill_batches, opening_user_requests
from team_skills.evolution.experience_admission import ADMISSION_VERSION, admitted_sessions
from team_skills.evolution.experience_evidence import turn_evidence
from team_skills.evolution.experience_staging import stage_distilled_experience
from team_skills.evolution.methodology import MethodologyOutputError
from team_skills.evolution.model import model_for
from team_skills.evolution.repository import EvolutionRepository
from team_skills.library.repository import (
    SkillLibraryError,
    SkillLibraryRepository,
    SkillMutationConflict,
    SkillNotFound,
)
from team_skills.library.store import snapshot
from teamEvolver.managed_agents import MAError
from teamEvolver.prompts.experience.distillation import MANUAL_DISTILL
from teamEvolver.runtime import HandlerResult


async def distill_selected(llm, *, name, sessions, published, checkpoint=None, current_ma_prompt=None):
    sessions = list((await admitted_sessions(llm, sessions)).values())
    # Keep the opening request and recent turns from each selected Session.
    indexed = {
        s["session_id"]: [
            (i, turn) for i, turn in enumerate(s.get("turns") or [], 1)
            if isinstance(turn, dict) and any(turn.get(k) for k in ("prompt_text", "response_text", "tool_results"))
        ] for s in sessions
    }
    turns, signals = [], {}

    def add_turn(case, sid, item):
        number, turn = item
        ident = f"t{len(turns) + 1}"
        signals[ident] = {"session_id": sid, "turn": number}
        turns.append({"id": ident, "case": case, "turn": number, **turn_evidence(turn)})

    for case, (sid, queue) in enumerate(indexed.items(), 1):
        if queue:
            add_turn(case, sid, queue.pop(0))
    while any(indexed.values()):
        for case, (sid, queue) in enumerate(indexed.items(), 1):
            if queue:
                add_turn(case, sid, queue.pop())
    if not turns:
        return []
    turns.sort(key=lambda t: (t["case"], t["turn"]))
    return await distill_batches(llm, name=name, published=published,
                                 sources={s["session_id"]: s for s in sessions},
                                 evidence_key="turns", prompt=MANUAL_DISTILL, signals=signals, evidence=turns,
                                 quotes=[t[key] for t in turns for key in ("user", "assistant")],
                                 checkpoint=checkpoint, track_recurrence=True,
                                 opening_requests=opening_user_requests(sessions), current_ma_prompt=current_ma_prompt)


async def run_manual_experience(task, services):
    command = await load_command(task, services)
    if command["result"] is not None:
        return HandlerResult.succeed(task.task_id)
    payload = command["payload"]
    if payload.get("operation") == "automatic":
        return await run_automatic_experience(task, services, command)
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
                    limits=config.bundle_limits, actor=payload["actor"], config=config,
                    topics_only=bool(payload.get("merge_topics")),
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
    async with tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        await EvolutionRepository(tx).finish(
            conn, task.task_id, {**result, "notes": notes, "requires_scope_review": True},
        )
    return HandlerResult.succeed(task.task_id)
