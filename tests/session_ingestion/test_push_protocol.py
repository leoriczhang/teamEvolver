from session_ingestion.push.protocol import client_session_envelope
from team_skills.evolution.stages.summarize import _extract_session_metadata


def test_client_envelope_keeps_skill_fields_and_drops_unknown_turn_fields():
    body = {
        "schema_version": "teamevolver.agent-session.v2", "protocol_version": "2.0",
        "session_id": "chat-1", "business_time": "2026-12-24T09:56:50Z",
        "runtime": {"type": "trae"},
        "runtime_context": {"user_id": "alice", "client_source_id": "abc"},
        "turns": [{
            "turn_num": 1, "prompt_text": "hi", "response_text": "ok",
            "tool_calls": [], "tool_results": [],
            "used_skills": ["workflow"], "injected_skills": ["workflow", "other"],
            "skill_refs": [], "models": ["m"], "unknown_claim": "drop",
        }],
    }
    envelope = client_session_envelope(body)
    turn = envelope["turns"][0]
    assert turn["used_skills"] == ["workflow"]
    assert turn["injected_skills"] == ["workflow", "other"]
    assert "unknown_claim" not in turn
    session = {"turns": envelope["turns"]}
    _extract_session_metadata(session)
    assert session["_skills_referenced"] == {"workflow"}
    assert session["_skills_injected"] == {"workflow", "other"}
    assert session["_skills_reference_source"] == "explicit"
