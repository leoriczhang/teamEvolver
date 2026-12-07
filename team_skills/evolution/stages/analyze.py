"""Merged session analysis: one LLM call for value classification, summary,
and session-level judging.

Historically a session went through three separate LLM stages:

1. ``session_filter`` — decide whether the session is worth evolving.
2. ``summarize`` — produce a trajectory-aware analytical summary.
3. ``judge`` — score the session and tag evolution evidence.

They all consume the same trajectory, so this stage folds them into a single
call. To keep the output stable, the response is split into tagged sections
instead of one large JSON object — the long free-text summary lives in its own
tag, and each of the other two sections carries a small JSON payload:

  <classification>{"decision": ..., "confidence": ..., "reason": ...}</classification>
  <summary>...8-15 句纯文本...</summary>
  <judge>{...four dims, overall_score, evolution_evidence, reasons, rationale...}</judge>

The sections are split back into the exact three consumer shapes the rest of
the pipeline already expects, so no downstream reader changes:

- ``value_judge`` dict: ``decision`` / ``confidence`` / ``reason`` / ``mode``
  (see ``session_filter``; ``memory_candidates`` is kept as an empty list for
  shape parity only — no consumer reads it).
- ``session["_summary"]`` text (see ``summarize``).
- ``session["_judge_scores"]`` / ``_avg_prm`` via ``_apply_judge_scores``
  (see ``judge``), including ``evolution_evidence`` / ``evidence_reason``. The
  ``<judge>`` payload is the exact judge schema, so it is parsed by the judge
  stage's own ``_parse_scores`` — scoring stays byte-identical to standalone.

The focus block is chosen programmatically from the input session (whether it
actually used team Skills) and only the applicable branch is injected — the
prompt never carries both:

- used team Skills: focus on those Skills' own behaviour (routing correctness,
  spec violations, user corrections, defects) as the primary evidence.
- no team Skills: focus on whether the session contains reusable team SOP that
  could evolve into a NEW Skill.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Optional

from team_skills.evolution.stages.judge import (
    _apply_judge_scores,
    _extract_json_object,
    _extract_output_artifacts,
    _extract_source_artifacts,
    _parse_scores,
)
from team_skills.evolution.stages.summarize import (
    _build_session_payload,
    _extract_session_metadata,
    build_session_trajectory,
)
from team_skills.prompt_studio.entity_references import with_entity_references
from teamEvolver.evidence import bounded_evidence
from teamEvolver.llm import AsyncLLMClient
from teamEvolver.prompts.sessions.analysis import (
    ANALYSIS_EVIDENCE_RULES as _ANALYSIS_EVIDENCE_RULES,
)
from teamEvolver.prompts.sessions.analysis import (
    ANALYZE_SYSTEM as _ANALYZE_SYSTEM,
)
from teamEvolver.prompts.sessions.analysis import (
    CHILD_THREAD_FOCUS,
    SOP_ANALYSIS_FOCUS,
)
from teamEvolver.prompts.sessions.analysis import (
    EXPERIENCE_OUTPUT_ADDENDUM as _EXPERIENCE_OUTPUT_ADDENDUM,
)
from teamEvolver.prompts.sessions.analysis import (
    FOCUS_NO_SKILLS as _FOCUS_NO_SKILLS,
)
from teamEvolver.prompts.sessions.analysis import (
    FOCUS_WITH_SKILLS as _FOCUS_WITH_SKILLS,
)

_VALID_DECISIONS = {"valuable", "memory_candidate", "task_only", "chitchat"}


class SessionAnalysisError(RuntimeError):
    """Raised when mandatory Session Analyze cannot produce complete outputs."""


def _section(text: Any, tag: str) -> Optional[str]:
    """Extract the inner content of ``<tag>...</tag>`` from the reply.

    Returns ``None`` when the tag is absent (caller decides the fallback). The
    match is case-insensitive and tolerant of surrounding whitespace; the last
    occurrence wins so a tag echoed inside the prompt preamble cannot shadow the
    real answer.
    """
    raw = str(text or "")
    pattern = re.compile(
        rf"<{re.escape(tag)}\s*>(.*?)</{re.escape(tag)}\s*>",
        re.IGNORECASE | re.DOTALL,
    )
    matches = pattern.findall(raw)
    if not matches:
        return None
    return matches[-1].strip()


# Focus blocks: exactly one is injected based on whether the input session
# actually used team Skills. The prompt never carries both branches.


def _effective_analyze_system() -> str:
    try:
        from team_skills.prompt_studio.catalog import effective_prompt

        return effective_prompt("analyze_session", _ANALYZE_SYSTEM)
    except Exception:  # noqa: BLE001 - prompt wiring must not break the pipeline
        return with_entity_references("analyze_session", f"{_ANALYZE_SYSTEM}\n\n{SOP_ANALYSIS_FOCUS}")


def _compose_system(base: str, used_skills: list[str]) -> str:
    """Append exactly the focus block that matches this session.

    The branch is decided programmatically from the input session's actual
    team-Skill usage; only one block is injected so the model is never asked to
    pick between two branches.
    """
    if used_skills:
        focus = _FOCUS_WITH_SKILLS.format(skills=", ".join(used_skills[:20]))
    else:
        focus = _FOCUS_NO_SKILLS
    addendum = "" if _ANALYSIS_EVIDENCE_RULES in base else (
        f"\n\n{_EXPERIENCE_OUTPUT_ADDENDUM}\n\n{_ANALYSIS_EVIDENCE_RULES}"
    )
    child_focus = (
        CHILD_THREAD_FOCUS
    )
    return f"{base}\n\n{focus}{addendum}{child_focus}"


def _analyze_call_options() -> dict[str, Any]:
    try:
        from team_skills.prompt_studio.catalog import stage_call_options

        return stage_call_options("analyze_session")
    except Exception:  # noqa: BLE001 - retain stable defaults if settings corrupt
        return {"max_tokens": 32768, "temperature": 0.1}


def _session_used_skill_names(session: dict[str, Any]) -> list[str]:
    """Union of team Skills actually used across the session (top level + turns)."""
    names: list[str] = []
    top = session.get("used_skills")
    if isinstance(top, list):
        names.extend(str(s) for s in top if s)
    for turn in session.get("turns") or []:
        if not isinstance(turn, dict):
            continue
        used = turn.get("used_skills")
        if isinstance(used, list):
            names.extend(str(s) for s in used if s)
        if turn.get("agent_threads"):
            names.extend(_session_used_skill_names({"turns": turn["agent_threads"]}))
    seen: set[str] = set()
    return [s for s in names if s and not (s in seen or seen.add(s))]


def build_analysis_payload(session: dict[str, Any]) -> dict[str, Any]:
    """Full-trajectory payload for the merged analysis call.

    Combines the summarizer's interaction payload with the judge's source /
    output artifacts and lightweight metadata. ``used_skills`` is included as
    factual context (which Skills to critique); the focus-block choice itself
    is made programmatically in :func:`_compose_system`, not by the model.
    """
    payload = _build_session_payload(session)
    if session_id := session.get("_te_session_id") or session.get("session_id"):
        payload["session_id"] = str(session_id)
    if (session.get("runtime") or {}).get("type") == "managed-agents":
        source_id = ((session.get("runtime_context") or {}).get("source_session_id")
                     or (session.get("meta") or {}).get("ma_parent_session_id"))
        if isinstance(source_id, str) and source_id.startswith("sesn-"):
            payload["ma_session_id"] = source_id
    from team_skills.evolution.source_context import GUIDANCE, source_contract
    if contract := source_contract(session):
        payload["source_contract"] = contract
        payload["source_contract_guidance"] = GUIDANCE
    used_skills = _session_used_skill_names(session)
    payload["used_skills"] = used_skills
    payload["skills_referenced"] = sorted(session.get("_skills_referenced") or [])
    payload["has_tool_errors"] = bool(session.get("_has_tool_errors"))
    payload["prior_prm_scores"] = list(session.get("_prm_scores") or [])
    payload["avg_prm_before_judge"] = session.get("_avg_prm")
    # Structured interactions contain every tool and child thread. Sending the
    # textual trajectory too duplicates that evidence (and its provider cost).
    source_artifacts = _extract_source_artifacts(session)
    if source_artifacts:
        payload["source_artifacts"] = source_artifacts
    output_artifacts = _extract_output_artifacts(session)
    if output_artifacts:
        payload["output_artifacts"] = output_artifacts
    return payload


def _value_judge_from_payload(payload: dict[str, Any], *, model: str) -> Optional[dict[str, Any]]:
    if not isinstance(payload, dict):
        return None
    decision = str(payload.get("decision") or "").strip().lower()
    if decision not in _VALID_DECISIONS:
        return None
    confidence = payload.get("confidence")
    reason = payload.get("reason")
    if (
        not isinstance(confidence, (int, float))
        or isinstance(confidence, bool)
        or not math.isfinite(confidence)
        or not 0.0 <= confidence <= 1.0
        or not isinstance(reason, str)
        or not reason.strip()
    ):
        return None
    reason = reason.strip()
    if len(reason) > 500:
        reason = reason[:500]
    return {
        "decision": decision,
        "confidence": confidence,
        "reason": reason,
        # No consumer reads this list (verified across the codebase); kept as an
        # empty list only so the value_judge dict shape matches session_filter's.
        "memory_candidates": [],
        "mode": "merged",
        "model": model,
    }


async def analyze_session(
    llm: AsyncLLMClient,
    session: dict[str, Any],
) -> dict[str, Any]:
    """Run the merged analysis for one session.

    Side effects:
    - ``session["_trajectory"]`` and metadata are (re)built.
    - ``session["_summary"]`` is set to the merged summary text.
    - ``session["_judge_scores"]`` / ``_prm_scores`` / ``_avg_prm`` are applied
      when the merged JSON carries a full set of dimension scores.

    Returns the ``value_judge`` dict (decision/confidence/reason/mode/model;
    ``memory_candidates`` is always an empty list — no consumer reads it).
    Raises :class:`SessionAnalysisError` when the model call fails or any of the
    required classification, summary, or judge outputs is missing. Callers must
    not continue ingest with a heuristic substitute.
    """
    if llm is None:
        raise SessionAnalysisError("Session Analyze requires a configured LLM client")
    _extract_session_metadata(session)
    session["_trajectory"] = build_session_trajectory(session)

    used_skills = _session_used_skill_names(session)
    payload = build_analysis_payload(session)
    system_prompt = _compose_system(_effective_analyze_system(), used_skills)
    try:
        evidence = await bounded_evidence(
            llm, payload, call_options=_analyze_call_options(),
            trace_name="team_skills.evolution.analyze_session",
        )
        if "session_id" in payload:
            evidence = {**evidence, "session_id": payload["session_id"]}
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(evidence, ensure_ascii=False)},
        ]
        raw = await llm.chat(
            messages,
            **_analyze_call_options(),
            trace_name="team_skills.evolution.analyze_session",
            trace_tags=["evolve", "analyze"],
            trace_metadata={
                "component": "team_skills.evolution",
                "operation": "analyze_session",
                "source_session_id": str(session.get("session_id") or ""),
            },
        )
    except Exception as exc:  # noqa: BLE001 - normalize provider failures
        raise SessionAnalysisError(
            f"Session Analyze failed for {session.get('session_id') or '<unknown>'}: {exc}"
        ) from exc

    # All three tagged sections are mandatory. Persist nothing until the whole
    # response validates, so callers cannot observe a partially analyzed
    # session after a provider or schema failure.
    classification_raw = _section(raw, "classification")
    summary_raw = _section(raw, "summary")
    judge_raw = _section(raw, "judge")
    summary_text = (summary_raw if summary_raw is not None else "").strip()
    parsed = _extract_json_object(classification_raw) if classification_raw is not None else {}
    value_judge = _value_judge_from_payload(parsed, model=str(getattr(llm, "model", "") or ""))
    scores = _parse_scores(judge_raw) if judge_raw is not None else None

    missing: list[str] = []
    if value_judge is None:
        missing.append("classification")
    if not summary_text:
        missing.append("summary")
    if scores is None:
        missing.append("judge")
    if missing:
        raise SessionAnalysisError(
            "Session Analyze result incomplete for "
            f"{session.get('session_id') or '<unknown>'}: missing/invalid " + ", ".join(missing)
        )

    experiences = [
        item for item in scores.get("skill_experiences") or [] if str(item.get("skill_name") or "") in used_skills
    ]
    if "skill_experiences" in scores:
        scores["skill_experiences"] = experiences

    session["_summary"] = summary_text
    scores["source"] = "llm"
    _apply_judge_scores(session, scores)
    session["value_judge"] = value_judge
    return value_judge


def session_has_merged_outputs(session: dict[str, Any]) -> bool:
    """True only for a complete merged result with an explicit model source.

    Lets the evolution cycle reuse a complete analysis already persisted at
    ingest time.
    """
    if not str(session.get("_summary") or "").strip():
        return False
    scores = session.get("_judge_scores")
    verdict = session.get("value_judge")
    if (
        not isinstance(scores, dict)
        or scores.get("source") != "llm"
        or not isinstance(verdict, dict)
        or verdict.get("mode") != "merged"
        or _value_judge_from_payload(verdict, model="") is None
    ):
        return False
    return all(
        isinstance(scores.get(key), (int, float))
        and not isinstance(scores[key], bool)
        and math.isfinite(scores[key])
        and 0.0 <= scores[key] <= 1.0
        for key in ("overall_score", "task_completion", "response_quality", "efficiency", "tool_usage")
    )
