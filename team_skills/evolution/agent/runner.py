"""The plan → act → submit agent loop runner for skill evolution stages.

One runner serves all three stages (evolve_skill / create_skill / merge);
the stage only selects the round-1 card, the tool set, and the final
schema (see tools.build_protocol_appendix). Round structure:

* Round 1 forces a plan; the plan gate exits early on skip or on missing
  team-skill evidence (one correction round first).
* Act rounds execute batched tool calls and feed observations back.
* A final turn is validated (contract.validate_final + file_changes
  pre-validation + content/staging finalize); errors become one correction
  round.
* A round cap with a must-submit warning on the penultimate round and a
  best-effort close from the staged state at exhaustion.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable, Optional

from team_skills.evolution.agent.cards import (
    build_merge_card,
    build_round1_user_msg,
    methodology_card,
    render_observation_message,
)
from team_skills.evolution.agent.contract import (
    normalize_classification,
    parse_turn,
    validate_final,
)
from team_skills.evolution.agent.tools import ToolContext, ToolRegistry, build_protocol_appendix
from team_skills.evolution.experience.recurrence import CONTEXT_KEY, cites_recurrence
from team_skills.evolution.kernel.enums import DecisionAction
from team_skills.evolution.session_processing import supports_method
from teamEvolver.evidence import MODEL_EVIDENCE_BYTES, bounded_evidence, byte_size, dumps
from teamEvolver.prompts.skills.agent import (
    CANDIDATE_DISTINCTION_REQUIRED,
    CONTINUE_ACCEPTED_PLAN,
    EDIT_ANCHOR_NOTE,
    FIRST_PLAN_NOTICE,
    HISTORY_COMPACTION_FALLBACK,
    IMPROVEMENT_CONTENT_REQUIRED,
    INVALID_TURN_TEMPLATE,
    MERGE_NAME_REQUIRED,
    METHOD_REVIEW_REQUIRED,
    PLAN_ACCEPTED_NOTICE,
    PLAN_CORRECTION_TEMPLATE,
    READ_EXISTING_CANDIDATES,
    READ_PROMOTED_EXPERIENCE,
    READ_SELECTED_CANDIDATES,
    REVIEW_MISSING_METHODS,
)

logger = logging.getLogger(__name__)


def _task_boundary(decision, ctx):
    from team_skills.evolution.methodology import user_turns
    boundary = decision.get("task_boundary") or {}
    if not all(isinstance(boundary.get(key), str) and boundary[key].strip()
               for key in ("trigger", "deliverable", "acceptance", "why_separate")):
        return ["create_skill requires task_boundary: trigger, deliverable, acceptance, why_separate"]
    ids = boundary.get("evidence_session_ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i in ctx.read_session_ids for i in ids):
        return ["task_boundary must cite read_session evidence for the independently requested deliverable"]
    quote = boundary.get("task_quote")
    if not isinstance(quote, str) or not quote.strip() or not any(
        quote.strip() in turn["text"] for sid in ids for turn in user_turns(ctx.sessions_by_id.get(sid, {}))
    ):
        return ["用 read_session(part=user_turns) 查阅已引来源；task_quote 必须逐字引用说明交付目标的用户原话"]
    closest = boundary.get("closest_skill")
    if ctx.stage == "create_skill" and ctx.existing_skill_names and (
        not isinstance(closest, str) or closest not in ctx.existing_skill_names or closest not in ctx.read_library_names
    ):
        return ["Read the closest published Skill and compare absorbing this step before creating a new route"]
    return []

DEFAULT_MAX_ROUNDS = 12
DEFAULT_MAX_TOOL_CALLS_PER_ROUND = 8
PLANNING_FINAL_RESERVE_SECONDS = 120


def _unreviewed_methods(plan, methods, sources):
    reviews = plan.get("methodology_reviews")
    valid = set()
    for method in methods:
        for row in reviews if isinstance(reviews, list) else []:
            if not isinstance(row, dict) or row.get("methodology_id") != method["methodology_id"]:
                continue
            ids = row.get("evidence_session_ids")
            if (isinstance(row.get("reason"), str) and row["reason"].strip()
                    and supports_method(method, ids, sources)):
                valid.add(method["methodology_id"])
    return sorted({method["methodology_id"] for method in methods} - valid)


def _unread_experiences(decision, leads, ctx):
    errors = []
    for claim in (decision.get("evidence_classification") or {}).get("team_skill", []):
        path = claim.get("experience_path") if isinstance(claim, dict) else None
        if not isinstance(path, str) or not path:
            continue
        checked = {"evidence_classification": {"team_skill": [claim]}}
        if (path not in ctx.read_bundle_paths or not cites_recurrence(checked, leads, ctx.sessions)
                or not set(claim["supporting_session_ids"]) <= ctx.read_outcome_ids):
            errors.append(READ_PROMOTED_EXPERIENCE.format(path=path))
    return errors


def _round_trace(trace_kwargs: Optional[dict], round_no: int) -> dict:
    """Reuse one trace_session per loop; annotate the round in metadata."""
    if not trace_kwargs:
        return {}
    kwargs = dict(trace_kwargs)
    metadata = dict(kwargs.get("trace_metadata") or {})
    metadata["round"] = round_no
    kwargs["trace_metadata"] = metadata
    return kwargs


def _dump(stem: str, suffix: str, system: str, user_msg: str, raw: Optional[str]) -> None:
    if not stem:
        return
    try:
        from team_skills.evolution.stages.execute import _write_debug_dump

        _write_debug_dump(f"{stem}{suffix}", system, user_msg, raw)
    except Exception:  # noqa: BLE001 - debug dumps must never break the loop
        pass


def _loop_state(ctx: ToolContext, plan_action: Optional[str], round_no: int, max_rounds: int) -> dict:
    return {
        "round": f"{round_no}/{max_rounds}",
        "stage": ctx.stage,
        "plan_action": plan_action,
        "staged": {
            "applied_edits": ctx.applied_edits,
            "content_chars": len(ctx.staged_content),
        },
        "sessions_read": list(ctx.read_session_ids),
        "candidates_read": list(ctx.read_candidate_ids),
    }


def _prevalidate_file_changes(skill: dict, ctx: ToolContext) -> str:
    """Run materialize_bundle_changes as a submit-time pre-check; '' when ok."""
    if not ctx.current_skill:
        return ""  # create stage: no bundle to validate against
    try:
        from team_skills.evolution.kernel.bundle_changes import materialize_bundle_changes
        from team_skills.library.bundle import candidate_skill_bundle

        materialize_bundle_changes(
            skill,
            current_bundle=candidate_skill_bundle(ctx.current_skill),
            file_changes=skill.get("file_changes") or [],
            editable_paths=ctx.editable_files.keys(),
            **ctx.bundle_contract,
        )
        return ""
    except Exception as exc:  # noqa: BLE001 - surfaced to the model as a correction
        return f"file_changes 校验失败：{exc}"


def _accept_final(
    normalized: dict,
    ctx: ToolContext,
    stage: str,
) -> tuple[Optional[dict], list[str]]:
    """Turn a validated decision into the final stage result (or errors)."""
    if stage == "merge":
        if normalized.get("name") != ctx.skill_name:
            return None, [MERGE_NAME_REQUIRED]
        return normalized, []
    if normalized.get("action") == DecisionAction.SKIP:
        return normalized, []

    action = normalized["action"]
    selected = [normalized["target_candidate_id"]] if normalized.get("target_candidate_id") else []
    selected.extend(normalized.get("source_candidate_ids") or [])
    if any(ident not in ctx.read_candidate_ids for ident in selected):
        return None, [READ_SELECTED_CANDIDATES]
    if action == DecisionAction.MERGE:
        return normalized, []
    unread = sorted(set(ctx.relevant_candidate_ids) - set(ctx.read_candidate_ids))
    if action == DecisionAction.CREATE and unread:
        return None, [READ_EXISTING_CANDIDATES.format(unread=unread)]
    if action == DecisionAction.CREATE and ctx.relevant_candidate_ids and not normalized.get("candidate_distinction"):
        return None, [CANDIDATE_DISTINCTION_REQUIRED]
    if action == DecisionAction.CREATE and (errors := _task_boundary(normalized, ctx)):
        return None, errors
    skill = dict(normalized.get("skill") or {})
    if stage == "create_skill" and action != DecisionAction.CREATE and not selected and (
        skill.get("name") not in ctx.existing_skill_names or skill["name"] not in ctx.read_library_names
    ):
        return None, ["To improve a published Skill, read its existing entry; a new route requires create_skill"]
    if action == DecisionAction.IMPROVE:
        if not str(skill.get("content") or "").strip():
            # Only fall back to staged content when edits were actually
            # applied, or when this is a bundle-only improve (body unchanged).
            if ctx.applied_edits > 0 or skill.get("file_changes"):
                skill["content"] = ctx.staged_content
            else:
                return None, [
                    IMPROVEMENT_CONTENT_REQUIRED
                ]
        skill.pop("edits", None)
        if not skill.get("description"):
            skill["description"] = str((ctx.current_skill or {}).get("description") or "")
        if not skill.get("category"):
            skill["category"] = str((ctx.current_skill or {}).get("category") or "general")
        skill["edit_stats"] = {
            "applied": ctx.applied_edits,
            "attempts": max(1, ctx.propose_attempts),
        }

    if skill.get("file_changes"):
        error = _prevalidate_file_changes(skill, ctx)
        if error:
            return None, [error]

    normalized["skill"] = skill
    return normalized, []


def _best_effort(
    stage: str,
    skill_name: str,
    ctx: ToolContext,
    plan_record: Optional[dict],
) -> Optional[dict]:
    """Close the loop from staged state when rounds ran out without a final."""
    if stage == "merge":
        return None

    classification = normalize_classification(
        (plan_record or {}).get("evidence_classification")
    )
    if (
        ctx.applied_edits > 0
        and ctx.staged_content
        and classification["team_skill"]
    ):
        skill = {
            "name": skill_name or str((ctx.current_skill or {}).get("name") or ""),
            "content": ctx.staged_content,
            "description": str((ctx.current_skill or {}).get("description") or ""),
            "category": str((ctx.current_skill or {}).get("category") or "general"),
            "edit_stats": {"applied": ctx.applied_edits, "attempts": max(1, ctx.propose_attempts)},
        }
        return {
            "action": DecisionAction.IMPROVE,
            "skill": skill,
            "rationale": "Agent loop 轮数耗尽；提交已暂存的编辑（best-effort）。",
            "evidence_classification": classification,
        }

    return None


def _plan_correction_message(plan: dict) -> str:
    return render_observation_message(
        {},
        [
            {
                "tool": "(plan-gate)",
                "ok": False,
                "error": PLAN_CORRECTION_TEMPLATE.format(action=str(plan.get("action_candidate") or "(未给出)")),
            }
        ],
    )


async def run_skill_agent(
    llm: Any,
    *,
    stage: str,
    system_prompt: str,
    skill_name: str = "",
    sessions: Optional[list[dict]] = None,
    current_skill: Optional[dict] = None,
    existing_skill_names: Optional[list[str]] = None,
    evolution_context: Optional[dict] = None,
    library_reader: Optional[Callable[[str], Any]] = None,
    candidate_reader: Optional[Callable[[str], Any]] = None,
    merge_versions: Optional[tuple[dict, dict]] = None,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
    max_tool_calls_per_round: int = DEFAULT_MAX_TOOL_CALLS_PER_ROUND,
    call_options: Optional[dict] = None,
    trace_kwargs: Optional[dict] = None,
    bundle_contract: Optional[dict] = None,
    debug_stem: str = "",
    round_log: Optional[list[dict]] = None,
    planning_budget: float | None = None,
) -> Optional[dict]:
    """Run the loop for one stage; returns the stage decision or None."""
    if stage not in {"evolve_skill", "create_skill", "merge"}:
        raise ValueError(f"unknown stage: {stage}")
    if stage == "merge" and not merge_versions:
        raise ValueError("merge stage requires merge_versions")

    sessions = list(sessions or [])
    existing_skill_names = list(existing_skill_names or [])
    call_options = dict(call_options or {})
    clock = asyncio.get_running_loop().time
    deadline = clock() + planning_budget if planning_budget is not None else None
    reserve = min(PLANNING_FINAL_RESERVE_SECONDS, planning_budget / 3) if deadline else 0
    shortened = False
    ctx = ToolContext(
        stage=stage,
        skill_name=skill_name,
        sessions=sessions,
        current_skill=current_skill,
        existing_skill_names=existing_skill_names,
        library_reader=library_reader,
        candidate_reader=candidate_reader,
        **({"bundle_contract": dict(bundle_contract)} if bundle_contract is not None else {}),
        compact_source_contracts=deadline is not None,
    )
    catalog = (evolution_context or {}).get("pending_candidates") or []
    source_scope = sorted({
        (str(item.get("connection_id") or ""), str(item.get("entry_agent_id") or ""))
        for item in (evolution_context or {}).get("execution_provenance") or []
        if isinstance(item, dict) and item.get("connection_id")
    })
    ctx.relevant_candidate_ids = [
        item["candidate_id"] for item in catalog
        if sorted(tuple(scope) for scope in item.get("scope") or []) == source_scope
    ]
    from team_skills.evolution.source_context import contract_card, current_prompt_card
    methods = (evolution_context or {}).get("corroborated_methodologies") or []
    recurring = (evolution_context or {}).get(CONTEXT_KEY) or []
    method_sources = {s["session_id"]: s for s in sessions if s.get("session_id")}
    exact_context = {
        **({"confirmed_consolidations": history} if
           (history := (evolution_context or {}).get("routing_history")) else {}),
        "candidate_catalog": [
            {key: item.get(key) for key in ("candidate_id", "skill_name", "revision", "status", "scope")}
            for item in catalog
        ],
        "source_contracts": contract_card(sessions, index_only=deadline is not None)
                            or (evolution_context or {}).get("source_contracts", ""),
        **({"current_ma_prompt": card} if (card := current_prompt_card(
            (evolution_context or {}).get("_ma_current_skill_prompt"))) else {}),
        "corroborated_user_methods": methodology_card(evolution_context),
        **({CONTEXT_KEY: recurring} if recurring else {}),
    }
    registry = ToolRegistry(ctx, max_calls_per_round=max_tool_calls_per_round)
    if (evolution_context or {}).get("_ma_current_skill_prompt"):
        debug_stem = ""
    appendix = build_protocol_appendix(
        stage, max_tool_calls_per_round=max_tool_calls_per_round
    )
    system = str(system_prompt or "").replace("{skill_name}", skill_name)
    if system:
        system = f"{system}\n\n{appendix}"
    if stage != "merge":
        from teamEvolver.prompts.skills.routing import DISCOVERY
        system += "\n\n" + DISCOVERY

    if stage == "merge":
        round1_user = build_merge_card(merge_versions[0], merge_versions[1])
        if evolution_context:
            round1_user += "\n\n## Merge evidence and constraints\n" + json.dumps(evolution_context, ensure_ascii=False)
    else:
        round1_user = build_round1_user_msg(
            stage=stage,
            skill_name=skill_name,
            sessions=sessions,
            current_skill=current_skill,
            existing_skill_names=existing_skill_names,
            evolution_context=evolution_context,
            compact_source_contracts=deadline is not None,
        )

    messages: list[dict] = [
        {"role": "system", "content": system},
        {"role": "user", "content": round1_user},
    ]
    _dump(debug_stem, "", system, round1_user, None)

    plan_record: Optional[dict] = None
    plan_action: Optional[str] = None
    plan_corrected = False
    method_skip_corrected = False
    audit = []

    def log_round(round_no: int, kind: str, **extra: Any) -> None:
        event = {"round": round_no, "type": kind, **extra}
        audit.append(event)
        logger.info("Skill planner stage=%s skill=%s round=%d event=%s", stage, skill_name, round_no, kind)
        if round_log is not None:
            round_log.append(event)

    for round_no in range(1, max_rounds + 1):
        force_submit = round_no == max_rounds or (
            deadline is not None and deadline - clock() <= reserve
        )
        if force_submit and round_no < max_rounds:
            shortened = True
            log_round(round_no, "deadline_submit")
        if (not force_submit or deadline is None) and byte_size(messages[1:]) > MODEL_EVIDENCE_BYTES:
            # Preserve the latest observation independently of older rounds.
            # The original sessions and staged Skill remain available to the
            # tools, so the agent can read exact edit anchors again.
            try:
                async with asyncio.timeout(
                    max(0, deadline - clock() - reserve) if deadline else None
                ):
                    history = await bounded_evidence(
                        llm, messages[1:-1], call_options=call_options,
                        trace_name="team_skills.evolution.agent.history",
                        max_bytes=MODEL_EVIDENCE_BYTES // 3,
                    )
                    latest = await bounded_evidence(
                        llm, messages[-1], call_options=call_options,
                        trace_name="team_skills.evolution.agent.latest",
                        max_bytes=MODEL_EVIDENCE_BYTES // 2,
                    )
            except TimeoutError:
                if deadline is None:
                    raise
                shortened = True
                force_submit = True
                log_round(round_no, "history_compaction_timeout")
                history = {"note": HISTORY_COMPACTION_FALLBACK}
                latest = str(messages[-1].get("content") or "")[:16_000]
            messages = [
                messages[0],
                {"role": "user", "content": dumps({
                    "history_evidence": history, "latest_observation": latest,
                    "exact_context": exact_context,
                    "authoritative_loop_state": _loop_state(ctx, plan_action, round_no, max_rounds),
                    "accepted_plan_evidence": normalize_classification(
                        (plan_record or {}).get("evidence_classification")
                    ),
                    "next_action": (
                        CONTINUE_ACCEPTED_PLAN
                        if plan_record is not None else FIRST_PLAN_NOTICE
                    ),
                    "edit_anchor_note": EDIT_ANCHOR_NOTE,
                })},
            ]
        if force_submit:
            messages.append({"role": "user", "content": render_observation_message(
                _loop_state(ctx, plan_action, round_no, max_rounds), [], must_submit=True,
            )})
        request_options = dict(call_options)
        request_budget = None
        if deadline is not None:
            request_budget = deadline - clock() - (0 if force_submit else reserve)
            if request_budget <= 0:
                shortened = True
                break
            configured = request_options.get("total_timeout_seconds")
            request_options["total_timeout_seconds"] = min(configured or request_budget, request_budget)
        try:
            async with asyncio.timeout(request_budget):
                raw = await llm.chat(messages, **request_options, **_round_trace(trace_kwargs, round_no))
        except TimeoutError:
            if deadline is None:
                raise
            shortened = True
            log_round(round_no, "request_timeout")
            if force_submit:
                break
            continue
        _dump(
            debug_stem,
            "" if round_no == 1 else f"_round{round_no:02d}",
            system,
            str(messages[-1].get("content") or ""),
            raw,
        )

        turn = parse_turn(raw)
        if not turn.get("ok") and force_submit:
            turn = parse_turn(raw, allow_repair=True)
        if not turn.get("ok"):
            log_round(round_no, "parse_error", error=str(turn.get("error")))
            if force_submit:
                break
            messages.append(
                {
                    "role": "user",
                    "content": render_observation_message(
                        _loop_state(ctx, plan_action, round_no, max_rounds),
                        [
                            {
                                "tool": "(protocol)",
                                "ok": False,
                                "error": INVALID_TURN_TEMPLATE.format(error=turn.get("error")),
                            }
                        ],
                        must_submit=round_no + 1 >= max_rounds,
                    ),
                }
            )
            continue

        turn_type = turn["type"]

        if force_submit and turn_type == "tool_calls":
            log_round(round_no, "final_turn_requires_decision")
            break

        if turn_type == "plan":
            if plan_record is not None:
                log_round(round_no, "duplicate_plan_rejected")
                messages.append({"role": "user", "content": render_observation_message(
                    _loop_state(ctx, plan_action, round_no, max_rounds), [],
                    must_submit=round_no + 1 >= max_rounds, notice=PLAN_ACCEPTED_NOTICE,
                )})
                continue
            plan = turn["plan"]
            candidate = str(plan.get("action_candidate") or "").strip()
            classification = normalize_classification(plan.get("evidence_classification"))
            if candidate == DecisionAction.SKIP:
                missing = _unreviewed_methods(plan, methods, method_sources)
                if missing and not method_skip_corrected and not force_submit:
                    method_skip_corrected = True
                    log_round(round_no, "methodology_review_required", methodology_ids=missing)
                    messages.append({"role": "user", "content": (
                        REVIEW_MISSING_METHODS.format(missing=", ".join(missing))
                        + exact_context["corroborated_user_methods"]
                    )})
                    continue
                log_round(round_no, "plan_skip")
                return {
                    "action": DecisionAction.SKIP,
                    "rationale": ("方法审查未完成：" + ", ".join(missing) + "。 " if missing else "")
                                 + str(plan.get("rationale") or ""),
                    "evidence_classification": classification,
                    "methodology_reviews": plan.get("methodology_reviews") or [],
                    "agent_audit": audit,
                }
            if not classification["team_skill"] and stage != "merge":
                if not plan_corrected:
                    plan_corrected = True
                    log_round(round_no, "plan_correction")
                    messages.append({"role": "user", "content": _plan_correction_message(plan)})
                    continue
                log_round(round_no, "plan_gate_skip")
                return {
                    "action": DecisionAction.SKIP,
                    "rationale": (
                        "Plan gate: action_candidate 非空但 team_skill 证据仍为空，终局 skip。"
                        + str(plan.get("rationale") or "")
                    ).strip(),
                    "evidence_classification": classification,
                    "agent_audit": audit,
                }
            plan_record = plan
            plan_action = candidate or None
            log_round(round_no, "plan_accepted", action=candidate)
            if force_submit:
                break
            messages.append(
                {
                    "role": "user",
                    "content": render_observation_message(
                        _loop_state(ctx, plan_action, round_no, max_rounds),
                        [
                            {
                                "tool": "(loop)",
                                "ok": True,
                                "message": PLAN_ACCEPTED_NOTICE,
                            }
                        ],
                    ),
                }
            )
            continue

        if turn_type == "tool_calls":
            observations = await registry.execute(turn["calls"])
            log_round(
                round_no,
                "tool_calls",
                tools=[str(call.get("tool") or "") for call in turn["calls"] if isinstance(call, dict)],
                candidate_reads=[
                    {key: observation[key] for key in ("candidate_id", "ok", "error") if key in observation}
                    for observation in observations if observation.get("tool") == "read_candidate"
                ],
            )
            messages.append(
                {
                    "role": "user",
                    "content": render_observation_message(
                        _loop_state(ctx, plan_action, round_no, max_rounds),
                        observations,
                        must_submit=round_no + 1 >= max_rounds,
                    ),
                }
            )
            continue

        # final
        decision = turn["decision"]
        normalized, errors = validate_final(decision, stage=stage)
        if not errors and stage != "merge" and normalized.get("action") == DecisionAction.SKIP:
            missing = _unreviewed_methods(decision, methods, method_sources)
            if missing:
                errors = [METHOD_REVIEW_REQUIRED
                          + ", ".join(missing)]
            elif methods:
                normalized["methodology_reviews"] = decision["methodology_reviews"]
        if not errors and recurring and normalized.get("action") != DecisionAction.SKIP:
            errors = _unread_experiences(normalized, recurring, ctx)
        if not errors:
            finalized, errors = _accept_final(normalized, ctx, stage)
            if finalized is not None:
                log_round(round_no, "final", action=str(finalized.get("action") or "merge"))
                return {**finalized, "agent_audit": audit}
        log_round(round_no, "final_rejected", errors=errors)
        if not force_submit:
            messages.append(
                {
                    "role": "user",
                    "content": render_observation_message(
                        _loop_state(ctx, plan_action, round_no, max_rounds),
                        [{"tool": "(validation)", "ok": False, "errors": errors}],
                        must_submit=round_no + 1 >= max_rounds,
                    ),
                }
            )
            continue
        break

    fallback = _best_effort(stage, skill_name, ctx, plan_record)
    if fallback and (not recurring or not _unread_experiences(fallback, recurring, ctx)):
        return {**fallback, "agent_audit": audit}
    if shortened:
        raise TimeoutError("Candidate planner exhausted its request budget without a valid decision")
    if stage == "merge":
        return None
    return {
        "action": DecisionAction.SKIP,
        "rationale": "Planner finished without a valid final decision",
        "planner_incomplete": True,
        "agent_audit": audit,
    }
