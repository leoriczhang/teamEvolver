"""
Session-level execution helpers for the current team_skills.evolution pipeline.

The three skill-writing stages (evolve / create / merge) run as a controlled
agent loop (plan → act → submit) implemented in ``team_skills.evolution.agent``:

- merge same-name conflicts when two evolved versions collide
- evolve an existing skill from aggregated session evidence
- create a brand-new skill from no-skill session groups

The wrappers drive the loop runner with per-stage call options and tracing.
"""

from __future__ import annotations

import json
import os
from contextvars import ContextVar
from typing import Any, Optional

from team_skills.evolution.entity_references import with_entity_references
from teamEvolver.evidence import unique_evidence
from teamEvolver.llm import AsyncLLMClient
from teamEvolver.prompts.skills.evolution import (
    CANDIDATE_CONSOLIDATION_RULE,
    COHORT_GUIDANCE,
    CREATE_FROM_SESSIONS_TEMPLATE,
    CROSS_CYCLE_TEMPLATE,
    EVOLVE_FROM_SESSIONS_TEMPLATE,
    HISTORICAL_EVIDENCE_GUIDANCE,
    RECONSIDERATION_GUIDANCE,
    SOP_EVOLUTION_FOCUS,
)
from teamEvolver.prompts.skills.evolution import (
    EVIDENCE_ROUTING_RULES as _EVIDENCE_ROUTING_RULES,
)
from teamEvolver.prompts.skills.evolution import (
    GENERALIZATION_RULES as _GENERALIZATION_RULES,
)
from teamEvolver.prompts.skills.evolution import (
    MERGE_SKILL_SYSTEM as _MERGE_SKILL_SYSTEM,
)
from teamEvolver.prompts.skills.evolution import (
    OUTPUT_LANGUAGE_RULE as _OUTPUT_LANGUAGE_RULE,
)
from teamEvolver.prompts.skills.evolution import (
    USER_OVERRIDE_RULE as _USER_OVERRIDE_RULE,
)


def _inject_shared_blocks(template: str) -> str:
    return (
        template.replace("__GENERALIZATION_RULES__", _GENERALIZATION_RULES)
        .replace("__USER_OVERRIDE_RULE__", _USER_OVERRIDE_RULE)
        .replace("__EVIDENCE_ROUTING_RULES__", _EVIDENCE_ROUTING_RULES)
        .replace("__OUTPUT_LANGUAGE_RULE__", _OUTPUT_LANGUAGE_RULE)
    )


# Expand the shared generalization / user-precedence blocks into the prompts
# that write skill content. Done once at import time.
_EVOLVE_FROM_SESSIONS_SYSTEM = _inject_shared_blocks(EVOLVE_FROM_SESSIONS_TEMPLATE)
_CREATE_FROM_SESSIONS_SYSTEM = _inject_shared_blocks(CREATE_FROM_SESSIONS_TEMPLATE)


def _effective_system(stage_id: str, fallback: str) -> str:
    """Apply any Prompt Studio override, with the built-in prompt as fallback."""
    try:
        from team_skills.evolution.prompt_studio import effective_prompt

        return effective_prompt(stage_id, fallback)
    except Exception:  # noqa: BLE001 - never let studio wiring break the pipeline
        if stage_id in {"evolve_skill", "create_skill"}:
            fallback = f"{fallback}\n\n{SOP_EVOLUTION_FOCUS}"
        return with_entity_references(stage_id, fallback)


def _stage_call_options(
    stage_id: str,
    *,
    max_tokens: int,
    temperature: float,
) -> dict[str, Any]:
    try:
        from team_skills.evolution.prompt_studio import stage_call_options

        return stage_call_options(stage_id)
    except Exception:  # noqa: BLE001 - retain stable stage defaults
        return {"max_tokens": max_tokens, "temperature": temperature}


# Loop budgets for the agent stages. Overridable by the orchestrator (which
# owns the engine config) via set_evolve_agent_limits; stage functions read
# the current values at call time so tests can monkeypatch the dict.
_AGENT_LIMITS: dict[str, int] = {
    "max_rounds": 12,
    "max_tool_calls_per_round": 8,
}
_TASK_AGENT_LIMITS: ContextVar[dict | None] = ContextVar("evolve_agent_limits", default=None)


def set_evolve_agent_limits(max_rounds: int, max_tool_calls_per_round: int) -> None:
    """Configure the agent-loop budgets used by the three skill stages."""
    _TASK_AGENT_LIMITS.set({
        "max_rounds": max(2, int(max_rounds or 12)),
        "max_tool_calls_per_round": max(1, int(max_tool_calls_per_round or 8)),
    })


def _agent_limits() -> dict:
    return _TASK_AGENT_LIMITS.get() or _AGENT_LIMITS


# Bundle contract used for submit-time file_changes pre-validation in the
# evolve stage. Defaults mirror EvolveServerConfig; the orchestrator pushes
# the live engine config here at startup (same pattern as the debug dir).
_BUNDLE_CONTRACT: dict[str, Any] = {
    "extensions": [".py", ".sh"],
    "max_file_bytes": 262144,
    "allow_delete": True,
}
_TASK_BUNDLE_CONTRACT: ContextVar[dict | None] = ContextVar("evolve_bundle_contract", default=None)


def set_evolve_bundle_contract(
    extensions: list[str], max_file_bytes: int, allow_delete: bool
) -> None:
    normalized = [
        f".{str(ext or '').strip().lower().lstrip('.')}"
        for ext in (extensions or [])
        if str(ext or '').strip().lstrip('.')
    ]
    _TASK_BUNDLE_CONTRACT.set({
        "extensions": normalized or [".py", ".sh"],
        "max_file_bytes": max(1, int(max_file_bytes or 262144)),
        "allow_delete": bool(allow_delete),
    })


def get_evolve_bundle_contract() -> dict[str, Any]:
    return dict(_TASK_BUNDLE_CONTRACT.get() or _BUNDLE_CONTRACT)


async def execute_merge(
    llm: AsyncLLMClient,
    existing_skill: dict,
    incoming_skill: dict,
    *,
    evolution_context: Optional[dict] = None,
) -> Optional[dict]:
    """Merge two versions of the same skill into one superior version."""
    from team_skills.evolution.agent.runner import run_skill_agent

    skill_name = str(existing_skill.get("name") or "")
    return await run_skill_agent(
        llm,
        stage="merge",
        skill_name=skill_name,
        evolution_context=evolution_context,
        system_prompt=_effective_system("merge", _MERGE_SKILL_SYSTEM) + CANDIDATE_CONSOLIDATION_RULE,
        merge_versions=(existing_skill, incoming_skill),
        max_rounds=_agent_limits()["max_rounds"],
        max_tool_calls_per_round=_agent_limits()["max_tool_calls_per_round"],
        call_options=_stage_call_options("merge", max_tokens=8192, temperature=0.3),
        trace_kwargs=_llm_trace_kwargs("merge_skill", skill_name=skill_name),
        debug_stem=(skill_name or "merge_skill").replace("/", "_"),
    )


def _build_cross_cycle_context(context: Optional[dict]) -> str:
    if not isinstance(context, dict) or not context:
        return ""
    debt = context.get("change_debt") if isinstance(context.get("change_debt"), dict) else {}
    reconsider = bool(debt.get("reconsideration_ready"))
    guidance = RECONSIDERATION_GUIDANCE if reconsider else HISTORICAL_EVIDENCE_GUIDANCE
    payload = {
        "total_evidence_sessions": context.get("total_evidence_sessions"),
        "current_session_count": context.get("current_session_count"),
        "recent_session_ids": context.get("recent_session_ids") or [],
        "historical_session_ids": context.get("historical_session_ids") or [],
        "tool_error_sessions": context.get("tool_error_sessions"),
        "defect_evidence_sessions": context.get("defect_evidence_sessions"),
        "exemplary_evidence_sessions": context.get("exemplary_evidence_sessions"),
        "mean_judge_score": context.get("mean_judge_score"),
        "change_debt": debt,
        "active_candidate_job_id": context.get("active_candidate_job_id") or "",
        "active_candidate_feedback": (
            unique_evidence(context.get("active_candidate_feedback"))
            if isinstance(context.get("active_candidate_feedback"), dict)
            else {}
        ),
    }
    return CROSS_CYCLE_TEMPLATE.format(payload=json.dumps(payload, ensure_ascii=False, indent=2), guidance=guidance)


def _build_evaluation_cohort_context(sessions: list[dict]) -> str:
    cohorts: dict[str, list[str]] = {}
    for session in sessions:
        runtime_context = (
            session.get("runtime_context")
            if isinstance(session.get("runtime_context"), dict)
            else {}
        )
        profile = str(
            runtime_context.get("evaluation_profile")
            or session.get("_evaluation_profile")
            or ""
        ).strip()
        session_id = str(session.get("session_id") or "").strip()
        if profile and session_id and session_id not in cohorts.setdefault(profile, []):
            cohorts[profile].append(session_id)
    controlled = {
        profile: session_ids
        for profile, session_ids in cohorts.items()
        if len(session_ids) >= 2
    }
    if not controlled:
        return ""
    return (
        "## Controlled evaluation cohorts\n\n"
        f"{json.dumps(controlled, ensure_ascii=False, indent=2)}\n\n"
        + COHORT_GUIDANCE
    )


def _llm_trace_kwargs(operation: str, *, skill_name: str = "", sessions: list[dict] | None = None) -> dict:
    run_id = os.environ.get("EVOBENCH_RUN_ID", "").strip()
    session_ids = [
        str(session.get("session_id") or "").strip()
        for session in (sessions or [])
        if str(session.get("session_id") or "").strip()
    ]
    tags = ["team-skill-evolver", "team_skills.evolution", operation]
    if run_id:
        tags.append(run_id)
    if skill_name:
        tags.append(f"skill:{skill_name}")
    tags.extend(session_ids[:20])
    metadata = {
        "source": "team-skill-evolver",
        "component": "team_skills.evolution",
        "operation": operation,
        "skill_name": skill_name or None,
        "evobench_run_id": run_id or None,
        "session_count": len(sessions or []),
        "session_ids": session_ids[:50],
    }
    return {
        "trace_name": f"team-skill-evolver:{operation}" + (f":{skill_name}" if skill_name else ""),
        "trace_tags": tags,
        "trace_metadata": metadata,
        "trace_session_id": f"team-skill-evolver:{run_id}:{operation}:{skill_name or 'no-skill'}" if run_id else "",
        "trace_user_id": run_id,
    }


async def evolve_skill_from_sessions(
    llm: AsyncLLMClient,
    skill_name: str,
    sessions: list[dict],
    current_skill: Optional[dict],
    existing_skill_names: list[str],
    *,
    evolution_context: Optional[dict] = None,
    candidate_reader: Optional[Any] = None,
) -> Optional[dict]:
    """Agent-loop decision + execution for one existing-skill session group."""
    from team_skills.evolution.agent.runner import PLANNING_BUDGET_SECONDS, run_skill_agent

    return await run_skill_agent(
        llm,
        stage="evolve_skill",
        planning_budget=PLANNING_BUDGET_SECONDS,
        system_prompt=_effective_system("evolve_skill", _EVOLVE_FROM_SESSIONS_SYSTEM),
        skill_name=skill_name,
        sessions=sessions,
        current_skill=current_skill,
        existing_skill_names=existing_skill_names,
        evolution_context=evolution_context,
        candidate_reader=candidate_reader,
        max_rounds=_agent_limits()["max_rounds"],
        max_tool_calls_per_round=_agent_limits()["max_tool_calls_per_round"],
        call_options=_stage_call_options(
            "evolve_skill",
            max_tokens=16384,
            temperature=0.4,
        ),
        trace_kwargs=_llm_trace_kwargs(
            "evolve_skill", skill_name=skill_name, sessions=sessions
        ),
        bundle_contract=get_evolve_bundle_contract(),
        debug_stem=skill_name.replace("/", "_"),
    )


async def create_skill_from_sessions(
    llm: AsyncLLMClient,
    sessions: list[dict],
    existing_skill_names: list[str],
    *,
    evolution_context: Optional[dict] = None,
    library_reader: Optional[Any] = None,
    candidate_reader: Optional[Any] = None,
) -> Optional[dict]:
    """Agent-loop decision + execution for the no-skill session bucket.

    ``library_reader`` is an optional async ``name -> SKILL.md text``
    callable the orchestrator wires to shared storage so the loop's
    read_library_skill tool can differentiate against existing skills.
    """
    from team_skills.evolution.agent.runner import PLANNING_BUDGET_SECONDS, run_skill_agent

    return await run_skill_agent(
        llm,
        stage="create_skill",
        planning_budget=PLANNING_BUDGET_SECONDS,
        system_prompt=_effective_system("create_skill", _CREATE_FROM_SESSIONS_SYSTEM),
        sessions=sessions,
        existing_skill_names=existing_skill_names,
        evolution_context=evolution_context,
        library_reader=library_reader,
        candidate_reader=candidate_reader,
        max_rounds=_agent_limits()["max_rounds"],
        max_tool_calls_per_round=_agent_limits()["max_tool_calls_per_round"],
        call_options=_stage_call_options(
            "create_skill",
            max_tokens=16384,
            temperature=0.4,
        ),
        trace_kwargs=_llm_trace_kwargs("create_skill", sessions=sessions),
        debug_stem="no_skill",
    )
