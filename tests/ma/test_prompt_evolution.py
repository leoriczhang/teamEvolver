import pytest

from session_ingestion.schemas import session_payload_hash
from team_ma.collection import runtime_snapshot
from team_ma.prompt_context import agent_prompt, skill_contract
from team_ma.prompt_evolution import evidence_for, validate_proposal
from team_skills.evolution.source_context import contract_card, current_prompt_card


def agent(id, version, system, skill=None):
    return {"id": id, "version": version, "system": system,
            "skills": [{"type": "custom", "skill_id": skill}] if skill else []}


def test_skill_contract_includes_entry_and_exact_owner_separate_from_history():
    graph = {"entry_agent_id": "entry", "agents": {
        "entry": agent("entry", 3, "Current routing"),
        "owner": agent("owner", 5, "Current Skill boundaries", "wanted"),
        "other": agent("other", 5, "Same-name Skill on another ID", "different"),
    }}
    current = skill_contract("link", graph, "wanted")
    assert [(a["id"], a["version"], a["binds_skill"]) for a in current["agents"]] == [
        ("entry", "3", False), ("owner", "5", True),
    ]
    old = {"session_id": "s1", "runtime": {"connection_id": "link", "agent_graph": {
        "entry_agent_id": "entry", "agents": {"entry": agent("entry", 2, "Historical routing override")},
    }}}
    assert "Historical routing override" in contract_card([old])
    assert "Historical routing override" not in current_prompt_card(current)
    assert "Current Skill boundaries" in current_prompt_card(current)
    assert "Same-name Skill" not in current_prompt_card(current)
    assert not skill_contract("link", graph, "unbound")


@pytest.mark.asyncio
async def test_missing_prompt_override_cannot_masquerade_as_historical_baseline():
    result = await runtime_snapshot(None, {"agent": {
        "id": "entry", "version": 2, "overridden_fields": ["system", "model"], "model": {"id": "m"},
    }})
    assert result["snapshot_missing"] and "agent_graph" not in result


@pytest.mark.asyncio
async def test_evolution_uses_independent_sessions_and_verifies_historical_passage_and_quotes():
    base = agent_prompt("entry", agent("entry", 5, "Check delivery receipts before replying."))
    records = {}
    for sid, parent, connection, system in [
        ("s1", "parent-a", "link", base["system"]),
        ("split", "parent-a", "link", base["system"]),
        ("s2", "parent-b", "link", base["system"]),
        ("overridden", "parent-c", "link", "Different System Prompt"),
        ("foreign", "parent-d", "other-link", base["system"]),
    ]:
        records[sid] = {"session_id": sid, "meta": {"ma_parent_session_id": parent},
                        "runtime": {"type": "managed-agents", "connection_id": connection, "agent_graph": {
                            "entry_agent_id": "entry", "agents": {"entry": agent("entry", 4, system)},
                        }}, "turns": [{"prompt_text": "I did not receive the file."}]}
    payloads = type("Payloads", (), {"get_session": staticmethod(records.__getitem__)})()
    sources = [{"session_id": sid, "content_ref": sid, "content_hash": session_payload_hash(row)}
               for sid, row in records.items()]
    cases = await evidence_for(payloads, sources, "link", base)
    assert [(case["session_id"], case["agent_version"]) for case in cases] == [
        ("s1", "4"), ("s2", "4"), ("overridden", "4"),
    ]
    edit = {"before": "Check delivery receipts", "after": "Check file delivery receipts",
            "reason": "Both sessions did not receive a file.",
            "evidence": [{"session_id": sid, "quote": "I did not receive the file"} for sid in ("s1", "s2")]}
    proposal = {"summary": "Delivery", "edits": [edit]}
    assert validate_proposal(base["system"], cases, proposal)["edits"] == [edit]
    edit["evidence"][1]["session_id"] = "overridden"
    with pytest.raises(ValueError, match="prompt_passage_not_supported_by_source"):
        validate_proposal(base["system"], cases, proposal)
    edit["evidence"][1]["session_id"] = "s2"
    edit["evidence"][1]["quote"] = "Unsupported quote"
    with pytest.raises(ValueError, match="unverified_prompt_citation"):
        validate_proposal(base["system"], cases, proposal)


def test_prompt_edits_cannot_overlap_or_match_multiple_places():
    evidence = [{"session_id": sid, "quote": sid} for sid in ("a", "b")]
    cases = [{"session_id": sid, "lines": [{"text": sid}], "effective_system": "first second third"}
             for sid in ("a", "b")]

    def edit(before):
        return {"before": before, "after": "replacement", "reason": "evidence", "evidence": evidence}

    with pytest.raises(ValueError, match="overlapping_prompt_edits"):
        validate_proposal("first second third", cases, {"summary": "edit",
                          "edits": [edit("first second"), edit("second third")]})
    with pytest.raises(ValueError, match="invalid_prompt_edit"):
        validate_proposal("first second first", cases, {"summary": "edit", "edits": [edit("first")]})
