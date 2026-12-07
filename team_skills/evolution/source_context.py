"""Small, allowlisted source contracts for text-only analysis of real Sessions."""
from __future__ import annotations

import hashlib
import json

from teamEvolver.prompts.shared.evidence import (
    SOURCE_CONTRACT_HEADER,
    SOURCE_CONTRACT_INDEX_GUIDANCE,
    SOURCE_CONTRACT_VISIBILITY,
)
from teamEvolver.prompts.skills.evolution import SOURCE_CONTRACT_GUIDANCE as GUIDANCE


def source_contract(session: dict) -> dict:
    if session.get("_source_contract"):
        return session["_source_contract"]
    runtime = session.get("runtime") or {}
    graph = runtime.get("agent_graph") or {}
    agents = [
        {"id": agent.get("id", ident), "version": agent.get("version"),
         "system": agent["system"]}
        for ident, agent in (graph.get("agents") or {}).items()
        if isinstance(agent, dict) and isinstance(agent.get("system"), str) and agent["system"]
    ]
    modalities = set()

    def scan(value):
        if isinstance(value, dict):
            kind = str(value.get("type") or "").lower()
            for modality in ("video", "image", "audio"):
                if modality in kind:
                    modalities.add(modality)
            for key, item in value.items():
                # Never copy URLs, credentials, environment config or binary data.
                if key in {"messages", "content", "attachments", "agent_threads"}:
                    scan(item)
        elif isinstance(value, list):
            for item in value:
                scan(item)

    for turn in session.get("turns") or []:
        scan(turn)
    if not agents and not modalities:
        return {}
    return {
        "connection_id": runtime.get("connection_id"),
        "entry_agent_id": graph.get("entry_agent_id"),
        "agents": agents,
        "input_modalities": sorted(modalities),
        "analysis_visibility": SOURCE_CONTRACT_VISIBILITY,
        "missing_materials": [
            {"reason": item.get("reason", "unavailable")}
            for item in runtime.get("materials_missing") or [] if isinstance(item, dict)
        ],
    }


def contract_index(contract: dict) -> dict:
    """Keep source identity and visibility while leaving system text on demand."""
    if not contract:
        return {}
    return {
        **contract,
        "agents": [{**{k: agent.get(k) for k in ("id", "version")},
                    "system_chars": len(agent.get("system") or "")}
                   for agent in contract.get("agents") or []],
    }


def contract_card(sessions: list[dict], *, index_only: bool = False) -> str:
    unique = {}
    for session in sessions:
        contract = source_contract(session)
        if contract:
            key = hashlib.sha256(json.dumps(contract, sort_keys=True).encode()).hexdigest()
            value = contract_index(contract) if index_only else contract
            unique.setdefault(key, {"contract": value, "session_ids": []})["session_ids"].append(
                session.get("session_id")
            )
    guidance = GUIDANCE + (SOURCE_CONTRACT_INDEX_GUIDANCE if index_only else "")
    return (SOURCE_CONTRACT_HEADER + guidance + "\n\n"
            + json.dumps(list(unique.values()), ensure_ascii=False)) if unique else ""


def current_prompt_card(contract):
    if not contract:
        return ""
    from teamEvolver.prompts.ma.evolution import CURRENT_SKILL_PROMPT_GUIDANCE

    return CURRENT_SKILL_PROMPT_GUIDANCE + json.dumps(contract, ensure_ascii=False)
