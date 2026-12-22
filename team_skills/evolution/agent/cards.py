"""Round-1 index cards and per-round observation rendering.

Progressive disclosure: the first user message carries only dense
one-line-per-session indexes and a skill outline; full session bodies and
skill content are loaded on demand through the loop's tools.
"""

from __future__ import annotations

import json
from typing import Optional

from team_skills.library.publication_policy import experience_path
from teamEvolver.prompts.skills.agent import (
    CORROBORATED_METHODS_CARD,
    CURRENT_EXPERIENCE_CARD,
    DISTILLED_EXPERIENCE_CARD,
    HISTORY_RECALL_GUIDANCE,
    PENDING_CANDIDATE_GUIDANCE,
    RECURRING_EXPERIENCE_CARD,
    RECURRING_SCENARIO_CARD,
    SKILL_OUTLINE_READ_GUIDANCE,
    SUBMIT_NOTICE,
)


def _compact(value: str, limit: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _gist(session: dict, limit: int = 160) -> str:
    return _compact(str(session.get("_summary") or ""), limit)


def _aggregate_stats(session: dict) -> str:
    aggregate = session.get("aggregate") or {}
    if not isinstance(aggregate, dict) or not aggregate:
        return ""
    parts: list[str] = []
    if aggregate.get("rollout_count"):
        parts.append(f"{aggregate['rollout_count']} rollouts")
    mean_score = aggregate.get("mean_score")
    if mean_score is not None:
        parts.append(f"mean ORM={mean_score:.3f}")
    if aggregate.get("success_count") or aggregate.get("fail_count"):
        parts.append(f"success={aggregate.get('success_count', 0)} fail={aggregate.get('fail_count', 0)}")
    if aggregate.get("stability"):
        parts.append(f"stability={aggregate['stability']}")
    return ", ".join(parts)


def _evidence_flags(session: dict) -> str:
    flags: list[str] = []
    avg_prm = session.get("_avg_prm")
    if avg_prm is not None:
        flags.append(f"avg PRM: {avg_prm}")
    stats = _aggregate_stats(session)
    if stats:
        flags.append(stats)
    if session.get("_has_tool_errors"):
        flags.append("has tool errors")
    skills = session.get("_skills_referenced") or set()
    if skills:
        flags.append(f"skills: {sorted(skills)}")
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
    if profile:
        flags.append(f"profile: {profile}")
    judge_scores = (
        session.get("_judge_scores")
        if isinstance(session.get("_judge_scores"), dict)
        else {}
    )
    evidence_kind = str(judge_scores.get("evolution_evidence") or "").strip().lower()
    if evidence_kind in {"defect", "exemplary"}:
        reason = str(judge_scores.get("evidence_reason") or "").strip()
        flags.append(f"evidence: {evidence_kind}" + (f" — {_compact(reason, 120)}" if reason else ""))
    return "; ".join(flags)


def build_session_index(sessions: list[dict], max_sessions: int = 200) -> str:
    """One dense line per session; full bodies load via ``read_session``."""
    from team_skills.evolution.session_processing import independent_session_id
    lines = [
        f"## Session evidence index ({len(sessions)} sessions)",
        "",
        "每行一个会话的紧凑索引。user-N 只在本组内标记同一用户；缺少标记的会话不能用于确认用户独立性。"
        "用 read_session(part=user_turns) 查看需求变化，用 trajectory / tail / full 核对执行与产出。",
        "conversation-N 相同即同一原会话的不同片段：连起来判断业务目标，不算多个独立任务。",
        "",
    ]
    user_refs: dict[str, int] = {}
    conversations: dict[str, int] = {}
    for session in sessions[:max_sessions]:
        session_id = str(session.get("session_id") or "?")
        entry = f"- `{session_id}`"
        if alias := str(session.get("user_alias") or "").strip():
            entry += f" | user-{user_refs.setdefault(alias, len(user_refs) + 1)}"
        if parent := independent_session_id(session):
            entry += f" | conversation-{conversations.setdefault(parent, len(conversations) + 1)}"
        gist = _gist(session)
        if gist:
            entry += f" | gist: {gist}"
        flags = _evidence_flags(session)
        if flags:
            entry += f" | {flags}"
        if not gist and not flags:
            entry += " | (no data)"
        lines.append(entry)
    if len(sessions) > max_sessions:
        lines.append(f"\n... and {len(sessions) - max_sessions} more sessions")
    return "\n".join(lines)


def build_skill_outline_card(skill: Optional[dict]) -> str:
    """Name/description/headings only — full content loads via ``read_skill``."""
    if not skill:
        return "## Current skill (outline)\n\n(no current skill)"
    content = str(skill.get("content") or "")
    headings = [
        line.strip()
        for line in content.splitlines()
        if line.lstrip().startswith("#")
    ]
    parts = [
        "## Current skill (outline)",
        "",
        f"Name: {skill.get('name', '')}",
        f"Description: {skill.get('description', '')}",
        f"Category: {skill.get('category', 'general')}",
        f"Content length: {len(content)} chars",
        "",
        "Headings:",
    ]
    if headings:
        parts.extend(headings[:60])
        if len(headings) > 60:
            parts.append(f"... and {len(headings) - 60} more headings")
    else:
        parts.append("(no headings)")
    editable = (
        skill.get("_editable_bundle_files")
        if isinstance(skill.get("_editable_bundle_files"), dict)
        else {}
    )
    if editable:
        parts.append("")
        parts.append("Editable bundle files:")
        parts.extend(
            f"- `{path}` ({len(str(text))} chars)"
            for path, text in sorted(editable.items())
        )
    parts.append("")
    parts.append(
        SKILL_OUTLINE_READ_GUIDANCE
    )
    return "\n".join(parts)


def build_merge_card(existing: dict, incoming: dict) -> str:
    """Both merge versions inlined (bounded inputs, no tools needed)."""
    return (
        f"## Version A (currently in shared storage, v{existing.get('_version', '?')})\n\n"
        f"Name: {existing.get('name', '')}\n"
        f"Description: {existing.get('description', '')}\n"
        f"Category: {existing.get('category', 'general')}\n\n"
        f"Content:\n```\n{existing.get('content', '')}\n```\n\n"
        f"---\n\n"
        f"## Version B (newly evolved)\n\n"
        f"Name: {incoming.get('name', '')}\n"
        f"Description: {incoming.get('description', '')}\n"
        f"Category: {incoming.get('category', 'general')}\n\n"
        f"Content:\n```\n{incoming.get('content', '')}\n```"
    )


def build_scratchpad_header(state: dict) -> str:
    return "## Loop state\n" + json.dumps(state, ensure_ascii=False)


def methodology_card(context):
    rows = (context or {}).get("corroborated_methodologies") or []
    if not rows:
        return ""
    return (
        CORROBORATED_METHODS_CARD
        + json.dumps(rows, ensure_ascii=False)
    )


def render_observation_message(
    state: dict,
    observations: list[dict],
    *,
    must_submit: bool = False,
    notice: str = "",
) -> str:
    """The user message fed back after each assistant turn."""
    parts = [
        build_scratchpad_header(state),
        "",
        "## Observations",
        json.dumps(observations, ensure_ascii=False, indent=2),
    ]
    if notice:
        parts.extend(["", notice])
    if must_submit:
        parts.extend(
            [
                "",
                SUBMIT_NOTICE,
            ]
        )
    return "\n".join(parts)


def build_round1_user_msg(
    *,
    stage: str,
    skill_name: str,
    sessions: list[dict],
    current_skill: Optional[dict],
    existing_skill_names: list[str],
    evolution_context: Optional[dict],
    compact_source_contracts: bool = False,
) -> str:
    """Round-1 user message for evolve/create (progressive disclosure card)."""
    # Lazy import avoids a circular module dependency (execute imports the
    # runner lazily inside its stage wrappers).
    from team_skills.evolution.stages.execute import (
        _build_cross_cycle_context,
        _build_evaluation_cohort_context,
    )

    parts: list[str] = []
    if catalog := (evolution_context or {}).get("routing_catalog"):
        parts.append(json.dumps({"routing_catalog": catalog}, ensure_ascii=False))
    if history := (evolution_context or {}).get("routing_history"):
        parts.append(json.dumps({"confirmed_consolidations": history}, ensure_ascii=False))
    if methods := methodology_card(evolution_context):
        parts.append(methods)
    if anchor := (evolution_context or {}).get("history_recall_anchor"):
        parts.append(HISTORY_RECALL_GUIDANCE + anchor)
    if notes := (evolution_context or {}).get("experience_inputs"):
        parts.append(
            DISTILLED_EXPERIENCE_CARD
            + json.dumps(notes, ensure_ascii=False)
        )
    if leads := (evolution_context or {}).get("recurring_experiences"):
        parts.append(
            RECURRING_EXPERIENCE_CARD
            + json.dumps(leads, ensure_ascii=False)
        )
        if queries := (evolution_context or {}).get("recurring_query_context"):
            parts.append(
                RECURRING_SCENARIO_CARD
                + json.dumps(queries, ensure_ascii=False)
            )
    from team_skills.evolution.source_context import contract_card, current_prompt_card
    if contract := contract_card(sessions, index_only=compact_source_contracts):
        parts.append(contract)
    if current_prompt := current_prompt_card((evolution_context or {}).get("_ma_current_skill_prompt")):
        parts.append(current_prompt)
    pending = (evolution_context or {}).get("pending_candidates") or []
    if pending:
        parts.append(PENDING_CANDIDATE_GUIDANCE
                     + json.dumps(pending, ensure_ascii=False))
    if stage == "evolve_skill":
        parts.append(build_skill_outline_card(current_skill))
        paths = sorted(path for path in (current_skill or {}).get("_editable_bundle_files", {})
                       if experience_path(path))
        if paths:
            parts.append(
                CURRENT_EXPERIENCE_CARD
                + "\n".join(paths)
            )
    cross_cycle = _build_cross_cycle_context(evolution_context)
    if cross_cycle:
        parts.append(cross_cycle)
    cohort = _build_evaluation_cohort_context(sessions)
    if cohort:
        parts.append(cohort)
    parts.append(build_session_index(sessions))
    parts.append(
        "## Existing skill names in the library\n\n"
        + (", ".join(existing_skill_names) or "(none)")
    )
    return "\n\n".join(parts)
