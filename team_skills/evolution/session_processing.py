"""Reuse mandatory ingest analysis; never run a second Session Judge."""
from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timezone

from session_ingestion.schemas import session_payload_hash
from team_skills.config import evidence_thresholds
from team_skills.evolution.stages.aggregate import aggregate_sessions_by_skill
from team_skills.evolution.stages.analyze import session_has_merged_outputs
from team_skills.evolution.stages.summarize import _extract_session_metadata, build_session_trajectory


async def load_sessions(descriptors: list[dict], payloads) -> list[dict]:
    sessions = []
    for descriptor in descriptors:
        raw = await asyncio.to_thread(payloads.get_session, descriptor["content_ref"])
        if session_payload_hash(raw) != descriptor["content_hash"]:
            raise ValueError("Session content hash changed after acceptance")
        session = copy.deepcopy(raw)
        if not session_has_merged_outputs(session):
            raise ValueError("Session requires mandatory ingest analysis before Skill Evolution")
        session.update({
            "session_id": descriptor["session_id"], "content_hash": descriptor["content_hash"],
            "user_alias": evidence_user(descriptor["user_id"], session),
            "business_time": descriptor.get("business_time"), "ingested_at": descriptor.get("ingested_at"),
        })
        _extract_session_metadata(session)
        session.pop("_range_facts", None)
        session["_range_connections"] = descriptor.get("range_connections", {})
        if "ma_evidence_ranges" in descriptor:
            # Only trusted, frozen descriptor metadata may narrow/authorize the group.
            session["_confirmed_ranges"] = descriptor["ma_evidence_ranges"]
            session["_range_facts"] = descriptor["range_facts"]
            session["_skills_referenced"] = ({r["skill_name"] for r in descriptor["ma_evidence_ranges"]}
                                            | set(descriptor.get("other_skills", ())))
        else:
            session.pop("_confirmed_ranges", None)
        session["_trajectory"] = build_session_trajectory(session)
        session["_avg_prm"] = session["_judge_scores"]["overall_score"]
        sessions.append(session)
    return sessions


def after_reset(session, boundary):
    """Old business Sessions stay old even when imported/analyzed again later."""
    if boundary is None:
        return True
    provenance = session.get("execution_provenance") or {}
    value = (session.get("business_time") or provenance.get("business_time")
             or session.get("ingested_at") or provenance.get("ingested_at"))
    if not value:
        return False
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value > boundary


def groups(sessions: list[dict]) -> dict[str, list[dict]]:
    return aggregate_sessions_by_skill(sessions)


def independent_session_id(session):
    """MA ranges and semantic splits share one real parent Session identity."""
    if session.get("_independent_session_id"):
        return session["_independent_session_id"]
    if str(session.get("session_id", "")).startswith("conversation_") and (session.get("meta") or {}).get(
        "analysis_revision"
    ):
        return session["session_id"]
    runtime = session.get("runtime") or {}
    if runtime.get("type") == "managed-agents":
        context = session.get("runtime_context") or {}
        parent = context.get("source_session_id") or (session.get("meta") or {}).get("ma_parent_session_id")
        if parent:
            return f"ma:{runtime.get('connection_id', '')}:{parent}"
    source = (session.get("runtime_context") or {}).get("client_source_id")
    if isinstance(source, str) and len(source) == 64 and all(c in "0123456789abcdef" for c in source):
        return f"client:{source}"
    return str(session.get("session_id") or "")


def evidence_user(user_id, session):
    attribution = ((session.get("runtime_context") or {}).get("user_attribution")
                   or (session.get("meta") or {}).get("user_attribution"))
    if str(user_id or "").startswith("unknown.") or attribution in {
        "identity_unavailable", "channel_identity_unavailable", "connection_default",
    }:
        return ""
    return user_id or ""


def evidence_counts(sessions: list[dict], config) -> dict[str, int]:
    min_sessions, min_users = evidence_thresholds(config)
    return {
        "sessions": len({sid for s in sessions if (sid := independent_session_id(s))}),
        "users": len({user for s in sessions if (user := evidence_user(s.get("user_alias"), s))}),
        "min_sessions": min_sessions,
        "min_users": min_users,
    }


def evidence_gap(sessions: list[dict], config, *, counts=None) -> str:
    if any(
        (s.get("runtime_context") or {}).get("candidate_job_id")
        and (s.get("runtime_context") or {}).get("candidate_sha256") for s in sessions
    ):
        return ""
    counts = counts if counts is not None else evidence_counts(sessions, config)
    if counts["sessions"] < counts["min_sessions"]:
        return "insufficient distinct Sessions for team evidence"
    if counts["users"] < counts["min_users"]:
        return "insufficient distinct users for team evidence"
    return ""


def supports_method(method, ids, sources):
    available = {row["session_id"] for row in method["evidence"]}
    if not isinstance(ids, list) or not all(isinstance(i, str) and i in available and i in sources for i in ids):
        return False
    counts = evidence_counts([sources[i] for i in ids], {
        "min_group_sessions": method.get("min_sessions", 2),
        "min_group_users": method.get("min_users", 0),
    })
    return counts["sessions"] >= counts["min_sessions"] and counts["users"] >= counts["min_users"]


def replay_cases(sessions: list[dict]) -> list[dict]:
    cases = []
    for session in sessions:
        context = session.get("runtime_context") or {}
        if context.get("candidate_job_id"):
            continue
        for turn in session.get("turns") or []:
            if not turn.get("prompt_text") or not turn.get("response_text"):
                continue
            cases.append({
                "case_id": f"{session['session_id']}:{int(turn.get('turn_num') or 0)}",
                "query": str(turn["prompt_text"])[:3000], "skill_ids": [],
                "checks": [{"id": "R01", "kind": "output", "text": str(turn["prompt_text"])[:3000]}],
                "materials": [], "provenance": {
                    "session_id": session["session_id"], "turn_num": int(turn.get("turn_num") or 0),
                    "session_snapshot": {
                        key: copy.deepcopy(session[key])
                        for key in ("session_id", "turns", "runtime", "runtime_context", "source")
                        if key in session
                    },
                    "source_runtime": copy.deepcopy(session.get("runtime") or {"type": session.get("source", "")}),
                    "source_runtime_context": copy.deepcopy(context),
                    "evidence_window": session.get("_evidence_window") or "recent",
                },
                "replay": {"progressive_disclosure": {"batch_size": 4}},
                "metadata": {"evaluation_profile": str(context.get("evaluation_profile") or "")},
            })
            if len(cases) == 6:
                return cases
    return cases
