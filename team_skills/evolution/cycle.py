"""Resumable Skill Evolution, executed exclusively by the shared Worker."""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from contextlib import nullcontext
from datetime import datetime, timezone

from team_replay.fingerprints import execution_provenance
from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.candidates.static_checks import validate_candidate_bundle
from team_skills.commands import enqueue_command, load_command
from team_skills.config import SkillsModuleConfig
from team_skills.evolution.candidate_pipeline import recover_failed_validations, submit_validation
from team_skills.evolution.change_review import plan_change_groups
from team_skills.evolution.experience.recurrence import (
    CONTEXT_KEY,
    add_historical_sources,
    cites_recurrence,
    read_originals,
    recurring_experiences,
    recurring_query_context,
)
from team_skills.evolution.experience.staging import experience_batch, published_experience_batch
from team_skills.evolution.history import evolution_feedback, skill_payload
from team_skills.evolution.kernel.bundle_changes import materialize_bundle_changes, select_editable_files
from team_skills.evolution.kernel.enums import NO_SKILL_KEY, DecisionAction
from team_skills.evolution.methodology import MethodologyOutputError, TurnSignalCache
from team_skills.evolution.owned_failures import repeated_owned_failures
from team_skills.evolution.pending import PendingCandidates, is_operator_methodology_seed
from team_skills.evolution.rebase import current_baseline, rebase_candidate
from team_skills.evolution.replay_case_synthesis import CrossSessionCaseSynthesisError
from team_skills.evolution.repository import EvolutionRepository, evidence_projection
from team_skills.evolution.session_processing import (
    after_reset,
    evidence_counts,
    evidence_gap,
    groups,
    load_sessions,
)
from team_skills.library.bundle import (
    candidate_skill_bundle,
    diff_skill_bundles,
    encode_bundle_payload,
)
from team_skills.library.publication_policy import changed_paths, experience_directory, experience_only, experience_path
from team_skills.library.repository import SkillLibraryRepository
from teamEvolver.observability.langfuse import private_trace_content
from teamEvolver.observability.task_logs import record_task_log
from teamEvolver.prompts.replay.templates import RECURRENCE_REPLAY_GUIDANCE
from teamEvolver.runtime import HandlerResult
from teamEvolver.runtime.capacity import TenantCapacity, read_capacity
from teamEvolver.runtime.leases import LeaseGuard

RESOURCE_HEARTBEAT_SECONDS = 15
MAX_EVOLUTION_RETRIES = 2


class EvidenceStageTimeout(TimeoutError):
    """The model could not produce one group's evidence within its budget."""


class PlanningDeferred(Exception):
    """Retry the affected Skill group without discarding drafts or rerunning siblings."""


class CandidateChangedDuringPlanning(PlanningDeferred):
    """The live Candidate no longer matches the proposal's input."""


def _check_formal_bundle(before, after, published):
    """Formal planning may delete a published note as part of its promotion."""
    changed = changed_paths(before, after)
    experience_changes = {path for path in changed if experience_directory(path)}
    return not experience_changes or (
        bool(changed - experience_changes)
        and before.get("SKILL.md") != after.get("SKILL.md")
        and all(experience_path(path) and path not in after and path in published
                for path in experience_changes)
    )


def _native_identity(head):
    if (head or {}).get("backend") == "managed-agents":
        return head.get("connection_id"), head.get("skill_id")
    return None


async def _prepare_branch(task, services, *, name, planning, current, names, context,
                          working_bundle, editable, config, planner, case_synthesizer, library_reader,
                          guard, handle, pending, published=None, stage_timeout=None):
    """Fork from frozen Evidence and join before any Candidate write."""
    async def propose():
        try:
            with private_trace_content(bool(context.get("_ma_current_skill_prompt"))):
                result = await asyncio.wait_for(
                    planner(name=name, sessions=planning, current=current, names=names, context=context,
                            config=config, library_reader=library_reader,
                            candidate_reader=pending.read if pending.items else None), timeout=stage_timeout,
                )
        except TimeoutError as exc:
            raise PlanningDeferred("Candidate planner could not finish within its request budget") from exc
        result = result or {"action": DecisionAction.SKIP, "rationale": "planner returned no proposal"}
        if (context.get("owned_failure_identity_limited") and not result.get("_owned_failure_repair")
                and not (context.get("methodology_identity_limited") or context.get("experience_identity_limited"))):
            return {"action": DecisionAction.SKIP,
                    "rationale": "No corroborated source repair with limited user identity"}, None, {}, {}
        if result.get("target_candidate_id"):
            target, bundle, sources, conflicts, inputs = await pending.prepare(
                result, context=context, config=config, current=current,
            )
            target_current = skill_payload(target["skill_name"], bundle)
            target_editable = select_editable_files(
                bundle, extensions=config.get("bundle_text_extensions"),
                max_file_bytes=config.get("bundle_edit_max_bytes"),
                max_prompt_bytes=config.get("bundle_prompt_max_bytes"),
            )
            if result.get("action") == DecisionAction.MERGE:
                from team_skills.evolution.source_context import contract_card
                merger = getattr(services, "extras", {}).get("skill_merger") or getattr(planner, "merge", None)
                if merger is None:
                    raise RuntimeError("skill_merger collaborator is required for merge_skill")
                merged = await asyncio.wait_for(merger(
                    target_current, sources, config=config, context={
                        "source_contracts": contract_card(planning),
                        "new_evidence": [{"session_id": s["session_id"], "summary": s.get("_summary")}
                                         for s in planning],
                        "rationale": result.get("rationale"),
                        "target_editable_files": target_editable,
                        "file_conflicts_requiring_explicit_upsert": sorted(conflicts),
                    },
                ), timeout=stage_timeout)
                if not merged:
                    raise CandidateStateError("Merge stage returned no consolidated Skill")
                proposed = {**target_current, **merged}
            else:
                proposed = {**target_current, **(result.get("skill") or {})}
            if proposed.get("name") != target["skill_name"]:
                raise CandidateStateError("selected Candidate name must be preserved")
            resolved = {change["path"] for change in proposed.get("file_changes") or []
                        if change.get("operation") == "upsert" and isinstance(change.get("content"), str)}
            if conflicts - resolved:
                raise CandidateStateError(f"unresolved Bundle file conflicts: {sorted(conflicts - resolved)}")
            material, diff = materialize_bundle_changes(
                proposed, current_bundle=bundle, file_changes=proposed.get("file_changes") or [],
                editable_paths=target_editable, **config.bundle_edit_options,
            )
            material["_pending_inputs"] = inputs
            material["_target_base_version"] = target["base_version"]
            material["_target_candidate"] = (target["candidate_id"], target["revision"])
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                library = SkillLibraryRepository(services.tx)
                head = await library.get_skill(conn, target["skill_name"])
                target_published = {}
                if head and (head.get("backend") == "managed-agents" or any(
                    experience_directory(path)
                    for path in changed_paths(bundle, candidate_skill_bundle(material))
                )):
                    target_published = await library.read_version_bundle(conn, target["skill_name"], head["version"])
                if head and head.get("backend") == "managed-agents":
                    material["_baseline_bundle"] = encode_bundle_payload(target_published)
                    material["_target_native_identity"] = _native_identity(head)
            if not _check_formal_bundle(bundle, candidate_skill_bundle(material), target_published):
                return _nonformal(result)
            if (head["version"] if head else 0) != target["base_version"]:
                raise CandidateStateError("selected Candidate published baseline changed")
            material["_target_reset_at"] = head.get("evolution_reset_at") if head else None
            static = await asyncio.to_thread(validate_candidate_bundle, material)
            return result, material, diff, static
        if result.get("action") == DecisionAction.SKIP or not result.get("skill"):
            return result, None, {}, {}
        proposed = dict(result["skill"])
        if not current and any(item["skill_name"] == proposed.get("name") for item in pending.items.values()):
            raise CandidateStateError("select the existing Candidate explicitly with target_candidate_id")
        if current:
            proposed = {**current, **proposed, "name": name}
            if result["action"] == DecisionAction.OPTIMIZE_DESC:
                proposed["content"] = current["content"]
        target_bundle, target_editable, target_version, target_candidate = working_bundle, editable, None, (None, 0)
        target_published = working_bundle if published is None else published
        target_reset_at = None
        if not current and proposed.get("name") in names:
            # A create-group planner can select an existing library Skill.
            # Its complete Bundle remains the baseline, including runtime files.
            library = SkillLibraryRepository(services.tx)
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                target_head = await library.get_skill(conn, proposed["name"])
                target_bundle = await library.read_version_bundle(conn, proposed["name"], target_head["version"])
                target_published = dict(target_bundle)
                candidates = CandidateRepository(services.tx)
                target_live = await candidates.live_for_skill(conn, proposed["name"])
                if target_live:
                    if target_live["status"] == "validating":
                        raise CandidateStateError("selected existing Skill Candidate is validating")
                    target_candidate = (target_live["candidate_id"], target_live["revision"])
                    if not await is_operator_methodology_seed(candidates, conn, target_live):
                        target_bundle = await candidates.read_bundle(conn, target_live["candidate_id"])
                        if experience_only(target_published, target_bundle):
                            return _nonformal(result)
            target_version = target_head["version"]
            target_reset_at = target_head.get("evolution_reset_at")
            target_current = skill_payload(proposed["name"], target_bundle)
            proposed = {**target_current, **proposed}
            target_editable = select_editable_files(
                target_bundle, extensions=config.get("bundle_text_extensions"),
                max_file_bytes=config.get("bundle_edit_max_bytes"),
                max_prompt_bytes=config.get("bundle_prompt_max_bytes"),
            )
        material, diff = materialize_bundle_changes(
            proposed, current_bundle=target_bundle, file_changes=proposed.get("file_changes") or [],
            editable_paths=target_editable, **config.bundle_edit_options,
        )
        if (not _check_formal_bundle(target_bundle, candidate_skill_bundle(material), target_published)
                or experience_only(target_published, candidate_skill_bundle(material))):
            return _nonformal(result)
        if candidate_skill_bundle(material) == target_bundle:
            return ({"action": DecisionAction.SKIP, "rationale": "Formal proposal did not change the Skill",
                     "agent_audit": result.get("agent_audit")}, None, {}, {})
        if target_version is not None:
            material["_target_base_version"] = target_version
            material["_target_candidate"] = target_candidate
            material["_target_reset_at"] = target_reset_at
            if target_head.get("backend") == "managed-agents":
                material["_baseline_bundle"] = encode_bundle_payload(target_published)
                material["_target_native_identity"] = _native_identity(target_head)
        static = await asyncio.to_thread(validate_candidate_bundle, material)
        return result, material, diff, static

    # The planner may mutate its working context; synthesis gets the same
    # Evidence snapshot, without this round's proposal or classification.
    methods = context.get("corroborated_methodologies") or []

    def synthesize(method_subset, *, require_coverage=False, promotion=False):
        relevant = {row["session_id"] for method in method_subset for row in method["evidence"]}
        if promotion:
            relevant.update(ref["session_id"] for lead in context[CONTEXT_KEY] for ref in lead["sources"])
        replay_evidence = sorted(planning, key=lambda s: s["session_id"] not in relevant)
        evidence_context = {k: v for k, v in context.items() if k not in {
            "pending_candidates", "corroborated_methodologies", "experience_inputs", "_ma_current_skill_prompt",
        }}
        if method_subset:
            evidence_context["corroborated_methodologies"] = method_subset
            evidence_context["require_methodology_coverage"] = require_coverage
        if promotion:
            evidence_context["recurrence_replay_guidance"] = RECURRENCE_REPLAY_GUIDANCE
        return asyncio.create_task(asyncio.wait_for(
            case_synthesizer(
                skill_name=name, sessions=copy.deepcopy(replay_evidence), candidate_skill={},
                evidence_context=copy.deepcopy(evidence_context),
            ), timeout=stage_timeout,
        ))

    # Reference review has no Dataset. When there are experience drafts, wait
    # for a formal edit before starting Case synthesis.
    dataset_work = None if context.get("experience_inputs") or context.get(CONTEXT_KEY) else synthesize(methods)
    proposal_work = asyncio.create_task(propose())

    async def wait(work):
        while not work.done():
            watched = {work}
            if work is proposal_work and dataset_work is not None and not dataset_work.done():
                watched.add(dataset_work)
            await asyncio.wait(watched, timeout=RESOURCE_HEARTBEAT_SECONDS, return_when=asyncio.FIRST_COMPLETED)
            if work.done():
                break
            if (dataset_work and dataset_work.done() and not dataset_work.cancelled()
                    and dataset_work.exception() is not None):
                error = dataset_work.exception()
                # Preserve planning when Replay evidence is unavailable.
                # The proposal may narrow the cases needed or skip outright.
                if not (work is proposal_work and isinstance(error, (CrossSessionCaseSynthesisError, TimeoutError))):
                    raise error
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.tasks.require_current(conn, task)
                if not await guard.heartbeat(conn, handle, lease_seconds=600):
                    raise RuntimeError("evolution resource lease lost")
        return work.result()

    try:
        result, material, diff, static = await wait(proposal_work)
        if material is None:
            return result, material, diff, static, []
        selected = linked_methodologies(result, methods, planning)
        recurrence = material["name"] == name and cites_recurrence(result, context.get(CONTEXT_KEY) or [], planning)
        if (context.get("experience_identity_limited") and not recurrence and not selected
                and not result.get("_owned_failure_repair")):
            return ({"action": DecisionAction.SKIP, "rationale": "No independently sourced experience cited",
                     "agent_audit": result.get("agent_audit")}, None, {}, {}, [])
        if (context.get("methodology_identity_limited") and not selected
                and not recurrence and not result.get("_owned_failure_repair")):
            return ({"action": DecisionAction.SKIP, "rationale": "No cited, corroborated methodology in proposal",
                     "agent_audit": result.get("agent_audit")}, None, {}, {}, [])
        if dataset_work is None:
            dataset_work = synthesize(selected, require_coverage=bool(selected), promotion=recurrence)
        elif result.get("_owned_failure_repair") and not selected and methods:
            dataset_work.cancel()
            await asyncio.gather(dataset_work, return_exceptions=True)
            dataset_work = synthesize([])
        selected_ids = {method["methodology_id"] for method in selected}
        def covered(cases):
            return {(case.get("provenance") or {}).get("methodology_id") for case in cases}

        try:
            try:
                candidate_cases = copy.deepcopy(await wait(dataset_work))
            except CrossSessionCaseSynthesisError:
                if not selected_ids:
                    raise
                candidate_cases = []
            if selected_ids and covered(candidate_cases) != selected_ids:
                dataset_work = synthesize(selected, require_coverage=True)
                candidate_cases = copy.deepcopy(await wait(dataset_work))
            if selected_ids and covered(candidate_cases) != selected_ids:
                raise CrossSessionCaseSynthesisError(
                    "Candidate's Replay Cases do not cover its corroborated methodologies")
        except (CrossSessionCaseSynthesisError, TimeoutError) as exc:
            result["replay_preparation"] = {
                "status": "unavailable", "reason": str(exc) or "Replay Case synthesis timed out",
            }
            candidate_cases = []
        # New Skill names only become available when planning finishes.
        for case in candidate_cases:
            case["skill_ids"] = [material["name"]]
        return result, material, diff, static, candidate_cases
    finally:
        tasks = [work for work in (proposal_work, dataset_work) if work is not None]
        for work in tasks:
            if not work.done():
                work.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def linked_methodologies(result, methods, sessions):
    from .session_processing import supports_method

    claims = (result.get("evidence_classification") or {}).get("team_skill") or []
    sources = {s["session_id"]: s for s in sessions}
    selected = []
    for method in methods:
        for claim in claims:
            if not isinstance(claim, dict) or claim.get("methodology_id") != method["methodology_id"]:
                continue
            ids = claim.get("supporting_session_ids")
            if supports_method(method, ids, sources):
                selected.append(method)
                break
    return selected


async def _inputs(task, services, payload, repo):
    """Freeze the input set once; resume uses exactly the same Session hashes."""
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        saved = await repo.branch(conn, task.task_id, "__inputs__")
    if saved is not None:
        return saved["sessions"]
    from team_skills.evolution.evidence_range import range_inputs
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        selected = await range_inputs(conn, repo, services.tx, payload)
        await services.tasks.require_current(conn, task)
        await repo.save_branch(
            conn, tenant_id=task.tenant_id, command_id=task.task_id, key="__inputs__",
            session_ids=[s["session_id"] for s in selected], result={"sessions": selected},
        )
    return selected


def _nonformal(result):
    return ({"action": DecisionAction.SKIP, "rationale": "Reference notes are produced by experience distillation",
             "agent_audit": result.get("agent_audit")}, None, {}, {})


async def _checkpoint_evidence(task, services, repo, guard, handle, *, key, planning, field, run,
                               identity=None, stage_timeout=None):
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        saved = await repo.branch(conn, task.task_id, key)
    inputs = sorted((s["session_id"], s.get("content_hash", "")) for s in planning)
    if saved is not None:
        if saved.get("evidence_inputs") == [list(i) for i in inputs] and saved.get("identity") == identity:
            return saved[field]
        if "evidence_inputs" not in saved and field == "methods":
            return saved[field] if set(saved["input_session_ids"]) == {sid for sid, _ in inputs} else []
        return []  # This command's checkpoint is stale.
    work = asyncio.create_task(asyncio.wait_for(run(), timeout=stage_timeout))
    try:
        while not work.done():
            await asyncio.wait({work}, timeout=RESOURCE_HEARTBEAT_SECONDS)
            if not work.done():
                async with services.tx.tenant_tx(task.tenant_id) as conn:
                    await services.tasks.require_current(conn, task)
                    if not await guard.heartbeat(conn, handle, lease_seconds=600):
                        raise RuntimeError("evolution resource lease lost")
        try:
            value = work.result()
        except TimeoutError as exc:
            raise EvidenceStageTimeout(str(exc) or "Model evidence stage timed out") from exc
    finally:
        if not work.done():
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        await repo.save_branch(
            conn, tenant_id=task.tenant_id, command_id=task.task_id, key=key, session_ids=[],
            result={"evidence_inputs": [list(i) for i in inputs], "identity": identity, field: value,
                    **({"requires_scope_review": True} if field == "notes" else {})},
        )
    return value


class LLMSkillPlanner:
    """Adapter to the existing LLM planner; no server, storage or lifecycle."""
    def __init__(self, llm):
        self.llm = llm

    async def __call__(self, *, name, sessions, current, names, context, config, library_reader,
                       candidate_reader=None):
        from team_skills.evolution.owned_failures import plan_owned_failure
        from team_skills.evolution.stages.execute import (
            _llm_trace_kwargs,
            _stage_call_options,
            create_skill_from_sessions,
            evolve_skill_from_sessions,
        )

        if name == NO_SKILL_KEY:
            return await create_skill_from_sessions(
                self.llm, sessions, names, evolution_context=context, library_reader=library_reader,
                candidate_reader=candidate_reader,
            )
        if current and (findings := context.get("repeated_owned_failures")):
            from team_skills.evolution.source_context import contract_card, current_prompt_card

            contract = context.get("_ma_current_skill_prompt")
            source_prompt = (current_prompt_card(contract) + "\n\n" + contract_card(sessions)
                             if contract else "")
            proposal = await plan_owned_failure(
                self.llm, name, current, findings,
                call_options=_stage_call_options("evolve_skill", temperature=0.2),
                trace_kwargs=_llm_trace_kwargs("owned_failure_repair", skill_name=name, sessions=sessions),
                **({"source_prompt_context": source_prompt} if source_prompt else {}),
            )
            if proposal:
                return proposal
            if context.get("owned_failure_identity_limited") and not (
                context.get("methodology_identity_limited") or context.get("experience_identity_limited")
            ):
                return None
        return await evolve_skill_from_sessions(
            self.llm, name, sessions, current, names, evolution_context=context,
            candidate_reader=candidate_reader, bundle_contract=config.bundle_edit_options,
        )

    async def merge(self, target, sources, *, context, config=None):
        import json

        from team_skills.evolution.stages.execute import execute_merge
        return await execute_merge(
            self.llm, target,
            {"name": target["name"], "content": json.dumps(sources, ensure_ascii=False)},
            evolution_context=context,
        )


async def run_cycle(task, services) -> HandlerResult:
    command = await load_command(task, services)
    if command["result"] is not None:
        return HandlerResult.succeed(task.task_id)
    p = command["payload"]
    config = SkillsModuleConfig(p["config_revision"], p["config"])
    planner = services.extras.get("skill_planner")
    case_synthesizer = services.extras.get("replay_case_synthesizer")
    payloads = services.extras.get("session_payloads")
    if planner is None or case_synthesizer is None or payloads is None:
        raise RuntimeError("skill_planner, replay_case_synthesizer and session_payloads collaborators are required")
    guard = LeaseGuard(services.leases)
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        handle = await guard.acquire(
            conn, tenant_id=task.tenant_id, resource_key="skill.evolve",
            owner_id=f"{task.task_id}:{task.fence}", lease_seconds=600,
        )
    if handle is None:
        # Concurrent commands can share evidence and candidates. Wait for the
        # current owner without treating time spent waiting as a failed run.
        return HandlerResult.defer("evolution_busy")
    try:
        _, capacity = await read_capacity(services, task.tenant_id)
        return await _cycle(task, services, p, config, planner, case_synthesizer, payloads, guard, handle,
                            capacity=capacity)
    finally:
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await guard.release(conn, handle)


async def _cycle(task, services, p, config, planner, case_synthesizer, payloads, guard, handle,
                 *, capacity=TenantCapacity()):
    repo = EvolutionRepository(services.tx)
    library = SkillLibraryRepository(services.tx)
    cands = CandidateRepository(services.tx)
    await recover_failed_validations(services, task.tenant_id)
    pending_catalog = await PendingCandidates.load(cands, services.tx, task.tenant_id, config)
    stage_timeout = capacity.evolution_stage_timeout_seconds
    signal_command = p.get("signal_checkpoint_command") or task.task_id

    async def signal_checkpoint(batch, extract, prompt):
        keys = ["__signals__:" + hashlib.sha256(json.dumps(
            [row, prompt, config.get("model")], ensure_ascii=False, sort_keys=True,
        ).encode()).hexdigest() for row in batch]
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            saved = await repo.branches(conn, signal_command, keys)
        missing = [(key, row) for key, row in zip(keys, batch, strict=True) if key not in saved]
        if missing:
            rows = await extract([row for _, row in missing])
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.tasks.require_current(conn, task)
                for (key, _), signals in zip(missing, rows, strict=True):
                    await repo.save_branch(conn, tenant_id=task.tenant_id, command_id=signal_command,
                                           key=key, session_ids=[], result={"signals": signals})
                    saved[key] = {"signals": signals}
        return [saved[key]["signals"] for key in keys]

    signal_cache = TurnSignalCache(signal_checkpoint)
    manual_ids = set(p.get("session_ids") or []) if p.get("reprocess") is True else set()
    descriptors = await _inputs(task, services, p, repo)
    sessions = await load_sessions(descriptors, payloads)
    target_skill = p.get("target_skill") if manual_ids else None
    session_groups = groups(sessions)
    if isinstance(p.get("retry_groups"), dict):
        session_groups = {
            name: [s for s in group if s["session_id"] in set(p["retry_groups"][name])]
            for name, group in session_groups.items() if name in p["retry_groups"]
        }
    if target_skill and not session_groups.get(target_skill):
        raise ValueError("Target Skill has no explicit use in the selected Sessions")
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        names = [s["name"] for s in await library.list_skills(conn)]

    async def library_reader(name):
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            _, bundle = await library.read_current_bundle(conn, name)
        return bundle["SKILL.md"].decode()

    async def prepare_group(name, group):
        from team_skills.library.store import evolution_skill_unmounted, snapshot

        cloud = snapshot(services.tx)
        if cloud and cloud.retired(name, connection_id=cloud.selected):
            return {"skill_name": name, "session_ids": [], "action": "skip",
                    "rationale": "Cloud Skill retired on the selected MA connection"}
        current_head = cloud.head(name) if cloud else None
        if await evolution_skill_unmounted(services.tx, current_head):
            return {"skill_name": name, "session_ids": [], "action": "skip",
                    "rationale": "Cloud Skill is not mounted on the current MA Agent"}
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            if not await guard.heartbeat(conn, handle, lease_seconds=600):
                raise RuntimeError("evolution resource lease lost")
            saved = await repo.branch(conn, task.task_id, name)
            historical = await repo.evidence(conn, name)
            head = await library.lock_evolution_head(conn, name)
            if (head or {}).get("deleted"):
                head = None
            published = await library.read_version_bundle(conn, name, head["version"]) if head else {}
            live = await cands.live_for_skill(conn, name)
            fusion_issue = ""
            if live and not current_baseline(live, head) and live["status"] == "open":
                try:
                    live = await rebase_candidate(
                        conn, services.tx, tenant_id=task.tenant_id, item=live, head=head,
                        limits=config.bundle_limits, latest=published,
                    )
                except CandidateStateError as exc:
                    fusion_issue = str(exc)
            operator_seed = await is_operator_methodology_seed(cands, conn, live)
            working_bundle = (
                await cands.read_bundle(conn, live["candidate_id"])
                if live and not operator_seed and not fusion_issue else published
            )
            prior_experience = (await published_experience_batch(conn, cands, head)
                                if any(map(experience_path, published)) else {})
        boundary = head.get("evolution_reset_at") if head else None

        def confirmed(s, target):
            return any((r["connection_id"], r["skill_id"]) == _native_identity(target)
                       and r["skill_name"] == (target or {}).get("name") for r in s.get("_confirmed_ranges", ()))

        scoped = any((r["connection_id"], r["skill_id"]) == _native_identity(head)
                     for r in config.get("ma_evidence_ranges") or [])
        rules = config.get("ma_evidence_ranges") or []
        connection_scope = p.get("connection_id")
        scoped_identities = {(r["connection_id"], r["skill_name"]) for r in rules}

        def allowed_history(item):
            facts = item.get("_range_facts") or {}
            provenance = item.get("execution_provenance") or {}
            connection = (facts.get("ma_connection_id") or provenance.get("connection_id")
                          or (item.get("runtime_context") or {}).get("connection_id"))
            if connection_scope and connection != connection_scope:
                return False
            if not scoped:
                return (connection, name) not in scoped_identities
            from team_skills.evolution.evidence_range import matches
            # Historical evidence lacking positive native identity/version proof stays excluded.
            row = {"decision": facts.get("decision"), "business_time": item.get("business_time"), "meta": facts}
            item["_confirmed_ranges"] = [r for r in rules if matches(row, r)]
            return confirmed(item, head)

        historical = [item for item in historical if allowed_history(item)]
        group = [s for s in group if (confirmed(s, head) if scoped or
                 any(r["skill_name"] == name for r in s.get("_confirmed_ranges", ())) else
                 s["session_id"] in manual_ids or after_reset(s, boundary))]
        exclusion_reasons = []
        current_execution = None
        fingerprints = getattr(services, "extras", {}).get("ma_automatic_fingerprints")
        if fingerprints:
            from team_replay.fingerprints import ineligibility_reason
            current_execution = await fingerprints(task.tenant_id)
            eligible_group, eligible_history = [], []
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                for source, output in ((group, eligible_group), (historical, eligible_history)):
                    for item in source:
                        if source is group and item["session_id"] in manual_ids and not item.get("_confirmed_ranges"):
                            output.append(item)
                            continue
                        reason = ineligibility_reason(item, current_execution)
                        if reason:
                            if source is group:
                                exclusion_reasons.append(reason)
                            await repo.archive_evidence(conn, name, item["session_id"], reason)
                        else:
                            output.append(item)
            group, historical = eligible_group, eligible_history
        if not group:
            return {"skill_name": name, "session_ids": [], "action": "skip",
                    "rationale": "; ".join(sorted(set(exclusion_reasons)))
                    or ("Confirmed MA evidence does not match the current Skill identity" if scoped else
                        "Previous Skill Evidence archived after manual update")}
        if saved is not None:
            if boundary and saved.get("evolution_reset_at") != boundary.isoformat():
                return {"skill_name": name, "session_ids": [], "action": "skip",
                        "rationale": "Previous branch archived after manual update"}
            if saved.get("candidate_id"):
                async with services.tx.tenant_tx(task.tenant_id) as conn:
                    previous = await cands.require(conn, saved["candidate_id"])
                if previous["status"] == "archived":
                    return {"skill_name": name, "session_ids": [], "action": "skip",
                            "rationale": "Previous Candidate archived after manual update"}
            return saved
        current = skill_payload(name, working_bundle)
        current_ids = {s["session_id"] for s in group}
        planning = group if target_skill else group + [s for s in historical if s["session_id"] not in current_ids]
        context = {
            "pending_candidates": pending_catalog.cards(),
            "skill_name": name, "total_evidence_sessions": len(planning),
            "current_session_count": len(group),
            "active_candidate_job_id": live["candidate_id"] if live and not operator_seed else "",
            "active_candidate_feedback": evolution_feedback(live["evaluation"]) if live and not operator_seed else {},
            "execution_provenance": [provenance for s in planning if (provenance := execution_provenance(s))],
        }
        if read_prompt := getattr(services, "extras", {}).get("ma_current_skill_prompt"):
            if contract := await read_prompt(task.tenant_id, head):
                context["_ma_current_skill_prompt"] = contract
                context["ma_current_skill_prompt_provenance"] = {
                    **contract, "agents": [{k: v for k, v in agent.items() if k != "system"}
                                          for agent in contract["agents"]],
                }
        manual = {
            "command_id": task.task_id, "actor": p.get("actor", ""),
            "session_ids": [s["session_id"] for s in group if s["session_id"] in manual_ids],
            "evidence": [evidence_projection(s) for s in group if s["session_id"] in manual_ids],
        } if manual_ids else {}
        if manual:
            context["manual_reprocess"] = {
                key: value for key, value in manual.items() if key != "evidence"
            }
        editable = select_editable_files(
            working_bundle, extensions=config.get("bundle_text_extensions"),
            max_file_bytes=config.get("bundle_edit_max_bytes"),
            max_prompt_bytes=config.get("bundle_prompt_max_bytes"),
        )
        if current:
            current["_editable_bundle_files"] = editable
            if findings := repeated_owned_failures(name, group, editable):
                context["repeated_owned_failures"] = findings
        batch = experience_batch(live, working_bundle, working_bundle, [], prior_experience)
        if sources := batch.get("sources"):
            context["experience_inputs"] = [
                {**note, "markdown": working_bundle[note["path"]].decode("utf-8", errors="replace")[:4000]}
                for note in sources if note["path"] in working_bundle
            ][:20]
        recurrence_pool = planning if target_skill else await add_historical_sources(
            task, services, repo, name, planning, batch, current_execution,
        )
        if rules or connection_scope:
            recurrence_pool = [s for s in recurrence_pool
                               if s.get("_evidence_window") != "historical" or allowed_history(s)]
        if leads := recurring_experiences(batch, working_bundle, recurrence_pool):
            planning = await read_originals(task, services, recurrence_pool, leads, payloads)
            if scoped:
                verified = {(s["session_id"], s["content_hash"]): s for s in recurrence_pool}
                for s in planning:
                    original = verified[s["session_id"], s["content_hash"]]
                    s["_confirmed_ranges"] = original["_confirmed_ranges"]
            context[CONTEXT_KEY] = leads
            if queries := recurring_query_context(leads, planning):
                context["recurring_query_context"] = queries
            context["total_evidence_sessions"] = len(planning)
            context["execution_provenance"] = [item for s in planning if (item := execution_provenance(s))]
        counts = evidence_counts(planning, config)
        gap = evidence_gap(planning, config, counts=counts)
        identity_only = gap == "insufficient distinct users for team evidence" and counts["users"] == 0
        miner = getattr(services, "extras", {}).get("skill_methodology_miner")
        if fusion_issue:
            gap, identity_only = fusion_issue, False
        elif live and live["status"] == "validating":
            gap = "Skill Candidate validation is running; retain Evidence for the next evolution"
            identity_only = False
        anonymous_repair = identity_only and bool(context.get("repeated_owned_failures"))
        if anonymous_repair:
            gap = ""
            context["owned_failure_identity_limited"] = True
        methods = []
        if miner and (not gap or identity_only):
            methods = await _checkpoint_evidence(
                task, services, repo, guard, handle, key=f"__methodology__:{name}", planning=planning,
                field="methods", run=lambda: miner(
                    name=name, sessions=planning, config=config, min_sessions=counts["min_sessions"],
                    min_users=counts["min_users"], signal_cache=signal_cache,
                ),
                stage_timeout=stage_timeout,
            )
        anonymous_draft = identity_only and bool(methods)
        recurrence_draft = identity_only and bool(context.get(CONTEXT_KEY))
        if recurrence_draft:
            context["experience_identity_limited"] = True
        if anonymous_draft or recurrence_draft:
            gap = ""
        if methods:
            context["corroborated_methodologies"] = methods
            context["methodology_identity_limited"] = anonymous_draft
        if gap:
            result, material, diff, static, candidate_cases = (
                {"action": DecisionAction.SKIP, "rationale": gap}, None, {}, {}, [],
            )
        else:
            result, material, diff, static, candidate_cases = await _prepare_branch(
                task, services, name=name, planning=planning, current=current, names=names, context=context,
                working_bundle=working_bundle, published=published, editable=editable, config=config, planner=planner,
                case_synthesizer=case_synthesizer, library_reader=library_reader, guard=guard, handle=handle,
                pending=pending_catalog, stage_timeout=stage_timeout,
            )
        record = {
            "skill_name": name, "session_ids": [s["session_id"] for s in group],
            "action": "skip", "rationale": str(result.get("rationale") or ""),
            "evidence_counts": counts,
            "evolution_reset_at": boundary.isoformat() if boundary else None,
            "execution_provenance": context["execution_provenance"],
            "agent_audit": result.get("agent_audit") or [],
            **({"methodologies": methods, "identity_limited": anonymous_draft} if methods else {}),
        }
        if manual:
            record["manual_reprocess"] = context["manual_reprocess"]
        if replay_preparation := result.get("replay_preparation"):
            record["validation_acceptance"] = replay_preparation
        selected_methods = linked_methodologies(result, methods, planning)
        identity_limited = anonymous_repair or anonymous_draft or recurrence_draft or any(
            method["identity_scope"] == "cross_session_identity_unknown" for method in selected_methods
        )
        if selected_methods:
            record["selected_methodology_ids"] = [method["methodology_id"] for method in selected_methods]
            record["identity_limited"] = identity_limited
        refresh_name = material["name"] if material else name
        if cloud and cloud.managed(refresh_name):
            await cloud.provider.refresh(cloud, refresh_name)
            if await evolution_skill_unmounted(services.tx, cloud.head(refresh_name)):
                return {"skill_name": name, "session_ids": [], "action": "skip",
                        "rationale": "Cloud Skill was unmounted before Candidate persistence"}
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            if not await guard.heartbeat(conn, handle, lease_seconds=600):
                raise RuntimeError("evolution resource lease lost")
            target_name = material["name"] if material else name
            latest_head = await library.lock_evolution_head(conn, target_name)
            expected_version = material.get("_target_base_version") if material else None
            if expected_version is None:
                expected_version = head["version"] if head else 0
            expected_reset = material.get("_target_reset_at", boundary) if material else boundary
            expected_native = (material or {}).get("_target_native_identity", _native_identity(head))
            target_is_scoped = any((rule["connection_id"], rule["skill_id"]) == _native_identity(latest_head)
                                   for rule in config.get("ma_evidence_ranges") or [])
            if ((latest_head["version"] if latest_head else 0) != expected_version
                    or _native_identity(latest_head) != expected_native
                    or (latest_head.get("evolution_reset_at") if latest_head else None) != expected_reset
                    or (material and target_is_scoped and not all(confirmed(s, latest_head) for s in planning))
                    or (material and any(
                        (not confirmed(s, latest_head) if scoped else
                         s["session_id"] not in manual_ids and not after_reset(s, expected_reset))
                        for s in planning))):
                record.update(action="skip", rationale="Skill changed while planning; previous proposal archived")
                material = None
            await repo.record_evidence(
                conn, tenant_id=task.tenant_id, name=name,
                sessions=[s for s in group if s["session_id"] not in manual_ids],
            )
            if material:
                if "_target_base_version" in material:
                    head = await library.get_skill(conn, material["name"])
                    if (head["version"] if head else 0) != material["_target_base_version"]:
                        raise CandidateStateError("published Skill changed while the planner was running")
                head = latest_head
                merge_inputs = material.get("_pending_inputs") or []
                if merge_inputs:
                    await cands.lock_merge_inputs(conn, tenant_id=task.tenant_id, inputs=merge_inputs)
                # A human edit while the model worked invalidates this proposal.
                latest = await cands.live_for_skill(conn, material["name"])
                expected_candidate = material.get("_target_candidate", (live["candidate_id"], live["revision"])
                                                  if live else (None, 0))
                if ((latest["candidate_id"], latest["revision"]) if latest else (None, 0)) != expected_candidate:
                    raise CandidateChangedDuringPlanning("candidate changed while the planner was running")
                if await is_operator_methodology_seed(cands, conn, latest):
                    if latest["status"] != "open":
                        raise CandidateStateError("operator methodology seed is still validating")
                    await cands.archive_for_skill(
                        conn, tenant_id=task.tenant_id, skill_name=material["name"], actor="evolution",
                        reason="Superseded by a separately generated Worker proposal from the published baseline",
                    )
                candidate_bundle = candidate_skill_bundle(material)
                source_detail = {}
                if material["name"] == name and head:
                    diff = diff_skill_bundles(published, candidate_bundle)
                    if batch.get("sources") or batch.get("incorporated"):
                        final_batch = experience_batch(None, working_bundle, candidate_bundle, [], batch)
                        source_detail = {
                            "experience_batch": final_batch, "experience": {"sources": final_batch["sources"]},
                        }
                groups = await plan_change_groups(
                    conn, library, head=head, base=published if material["name"] == name else None,
                    bundle=candidate_bundle, proposal=result.get("skill") or {})
                candidate = await cands.create(
                    conn, tenant_id=task.tenant_id, skill_name=material["name"],
                    bundle=candidate_bundle, limits=config.bundle_limits,
                    proposed_action="update" if head else "create", base_version=head["version"] if head else 0,
                    detail={
                        "rationale": record["rationale"], "session_ids": record["session_ids"],
                        "evidence_classification": result.get("evidence_classification") or {},
                        "agent_audit": result.get("agent_audit") or [],
                        "generation": {"actor": "evolution", "command_id": task.task_id},
                        "evolution_context": {k: v for k, v in context.items() if k != "_ma_current_skill_prompt"},
                        "replay_cases": candidate_cases,
                        "execution_provenance": context["execution_provenance"],
                        "edit_summary": material.get("edit_summary") or {},
                        "file_changes": material.get("file_changes") or [], "bundle_diff": diff,
                        "change_group_manifest": groups,
                        "static_validation": static,
                        **source_detail,
                        **({"replay_preparation": replay_preparation} if replay_preparation else {}),
                        **({"identity_limited": True} if identity_limited else {}),
                        **({
                            "methodologies": methods, "identity_limited": identity_limited,
                            "selected_methodology_ids": record.get("selected_methodology_ids") or [],
                        } if methods else {}),
                        **({"candidate_consolidation": {"inputs": merge_inputs, "action": str(result["action"])}}
                           if merge_inputs else {}),
                        **({"baseline_bundle": material.get("_baseline_bundle") or encode_bundle_payload(published),
                            "baseline_identity": {
                                "backend": "managed-agents", "skill_id": head["skill_id"],
                                "connection_id": head["connection_id"], "version": head["version"],
                            }} if head and head.get("backend") == "managed-agents" else {}),
                        **({"manual_reprocess": manual} if manual else {}),
                    },
                )
                if merge_inputs:
                    await cands.finish_merge(
                        conn, tenant_id=task.tenant_id, target=candidate, inputs=merge_inputs,
                    )
                record.update(action="candidate_created", candidate_id=candidate["candidate_id"],
                              candidate_revision=candidate["revision"])
                if merge_inputs:
                    record["merged_candidate_ids"] = [item["candidate_id"] for item in merge_inputs[1:]]
                if config.get("auto_evaluate") and not replay_preparation:
                    mode = "auto" if config.get("publish_mode") == "automatic" and not identity_limited else "evaluate"
                    if any(experience_path(path) and path in candidate_bundle
                           for path in changed_paths(published, candidate_bundle)):
                        mode = "evaluate"
                    try:
                        # Acceptance can fail on unavailable historical Replay
                        # inputs. Roll it back without discarding the proposal.
                        async with conn.transaction():
                            await submit_validation(
                                conn, services, tenant_id=task.tenant_id, candidate_id=candidate["candidate_id"],
                                command_id=f"evaluate:{candidate['candidate_id']}:r{candidate['revision']}",
                                config=config, actor="evolution", revision=candidate["revision"],
                                mode=mode,
                            )
                    except ValueError as exc:
                        await cands.record_validation_blocked(
                            conn, tenant_id=task.tenant_id, candidate_id=candidate["candidate_id"],
                            revision=candidate["revision"], reason=str(exc),
                        )
                        record["validation_acceptance"] = {"status": "blocked", "reason": str(exc)}
            await repo.save_branch(
                conn, tenant_id=task.tenant_id, command_id=task.task_id, key=name,
                session_ids=record["session_ids"], result=record,
            )
        return record

    group_limit = capacity.evolution_parallel_groups
    slots = asyncio.Semaphore(group_limit) if group_limit else nullcontext()

    async def bounded_group(name, group):
        async with slots:
            try:
                ids = {r["connection_id"] for s in group for r in s.get("_confirmed_ranges", ())
                       if r["skill_name"] == name}
                ids.update(conn for s in group if (conn := s.get("_range_connections", {}).get(name)))
                if ids:
                    from team_skills.library.store import skill_scope, snapshot
                    cloud = snapshot(services.tx)
                    if cloud and name in cloud.ambiguous:
                        async with skill_scope(services, task.tenant_id, connection_id=next(iter(ids)),
                                               isolate_connection=True):
                            return await prepare_group(name, group)
                return await prepare_group(name, group)
            except (MethodologyOutputError, EvidenceStageTimeout) as exc:
                # Successful groups and any earlier experience checkpoint remain
                # usable; retain this group's inputs for a subsequent cycle.
                await record_task_log("skill.group_failed", "warning", stage="evidence_extraction",
                                      skill_group=name, session_count=len(group), error_type=type(exc).__name__)
                return {
                    "skill_name": name, "session_ids": [s["session_id"] for s in group],
                    "action": "evidence_extraction_failed", "rationale": str(exc),
                }
            except (PlanningDeferred, TimeoutError) as exc:
                await record_task_log("skill.group_failed", "warning", stage="candidate_planning",
                                      skill_group=name, session_count=len(group), error_type=type(exc).__name__)
                return {
                    "skill_name": name, "session_ids": [s["session_id"] for s in group],
                    "action": "planning_deferred", "rationale": str(exc) or "Candidate preparation timed out",
                }

    pending = [asyncio.create_task(bounded_group(name, group)) for name, group in session_groups.items()
               if not target_skill or name == target_skill]
    try:
        # Keep successful sibling checkpoints when one group fails. Cancellation
        # still stops every planner and synthesis branch before releasing leases.
        outcomes = await asyncio.gather(*pending, return_exceptions=True)
        records = []
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                raise outcome
            records.append(outcome)
    finally:
        for work in pending:
            if not work.done():
                work.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await signal_cache.close()
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        failed = [r for r in records if r["action"] in {"evidence_extraction_failed", "planning_deferred"}]
        failed_sessions = {sid for r in failed for sid in r["session_ids"]}
        if p.get("config", {}).get("ma_evidence_ranges"):
            await repo.record_range_receipts(conn, task.tenant_id, task.task_id, [
                s for s in descriptors if s["session_id"] not in failed_sessions
            ])
        if not target_skill:
            await repo.consume(
                conn, tenant_id=task.tenant_id, command_id=task.task_id,
                sessions=[s for s in descriptors if s["session_id"] not in failed_sessions],
            )
        retry_job_id = ""
        retry_round = int(p.get("retry_round") or 0)
        if failed_sessions and retry_round < MAX_EVOLUTION_RETRIES:
            retry_ids = sorted(failed_sessions)
            retry_groups = {r["skill_name"]: sorted(set(r["session_ids"])) for r in failed}
            retry_job_id = "evolve:retry:" + hashlib.sha256(
                (task.task_id + f":{retry_round + 1}").encode()
            ).hexdigest()[:24]
            request = {"session_ids": retry_ids, "reprocess": True}
            if target_skill:
                request["target_skill"] = target_skill
            await enqueue_command(
                conn, services, tenant_id=task.tenant_id, command_id=retry_job_id, kind="skill.evolve",
                request=request,
                payload={
                    **request, "actor": p.get("actor") or "evolution",
                    "connection_id": p.get("connection_id", ""),
                    "config": p.get("config") or {}, "config_revision": p.get("config_revision"),
                    "accepted_at": p.get("accepted_at") or datetime.now(timezone.utc).isoformat(),
                    "retry_round": retry_round + 1,
                    "retry_groups": retry_groups,
                    "signal_checkpoint_command": signal_command,
                },
            )
        await repo.finish(conn, task.task_id, {
            **({"confirmed_ranges_applied": True, "ma_evidence_ranges": config.get("ma_evidence_ranges")}
               if config.get("ma_evidence_ranges") else {}),
            "status": "partial" if failed else "completed", "sessions": len(sessions), "evolutions": records,
            "candidates_queued": sum(r["action"] == "candidate_created" for r in records),
            **({"retry_job_id": retry_job_id} if retry_job_id else {}),
        })
    if failed:
        await record_task_log("skill.evolution_partial", "warning", status="partial",
                              group_count=len(records), failed_group_count=len(failed), retry_task_id=retry_job_id)
    return HandlerResult.succeed(task.task_id)
