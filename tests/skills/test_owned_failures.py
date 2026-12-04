from unittest.mock import AsyncMock

import pytest

from team_skills.evolution.owned_failures import plan_owned_failure, repeated_owned_failures


def session(identity, *, parent=None, command='python "/mnt/skills/publish-demo/run.py"'):
    return {
        "session_id": identity, "runtime": {"type": "managed-agents"},
        "runtime_context": {"source_session_id": parent or identity},
        "turns": [{
            "prompt_text": "Give me a finished video",
            "tool_calls": [{"id": "call-1", "function": {"arguments": {"command": command}}}],
            "tool_results": [{
                "tool_call_id": "call-1", "has_error": False,
                "content": ('Traceback (most recent call last):\n'
                            '  File "/mnt/skills/publish-demo/run.py", line 1\n'
                            'ValueError: platform directory rejected\n'),
            }],
        }],
    }


def test_repeat_uses_raw_receipt_and_distinct_parent_sessions():
    files = {"run.py": "raise ValueError('platform directory rejected')\n"}
    a, b = session("a"), session("b")
    a["turns"][0]["agent_threads"] = [dict(a["turns"][0])]
    a["turns"] = [
        {"prompt_text": "Make a video"},
        {"prompt_text": "Show me the outline"},
        {"prompt_text": "For final delivery, check the captions"},
        *a["turns"],
        {"prompt_text": "Continue", "response_text": "The publish step is still blocked"},
        {"prompt_text": "Keep the source"},
        {"prompt_text": "Stop for now"},
    ]
    assert not repeated_owned_failures("publish-demo", [a, session("split", parent="a")], files)
    grep = session("grep", command="grep /mnt/skills/publish-demo/run.py")
    assert not repeated_owned_failures("publish-demo", [a, grep], files)
    assert not repeated_owned_failures("other-skill", [a, b], files)
    findings = repeated_owned_failures("publish-demo", [a, b], files)
    assert [[r["session_id"] for r in f["evidence"]] for f in findings] == [["a", "b"]]
    blocked = findings[0]["evidence"][0]
    assert blocked["failure_turn"] == 4
    assert blocked["nearby_interaction"][0]["user"] == "For final delivery, check the captions"
    assert blocked["nearby_interaction"][2]["user"] == "Continue"


@pytest.mark.asyncio
async def test_proposal_requires_two_citations_and_applies_exact_source_edit():
    files = {"run.py": "raise ValueError('platform directory rejected')\n"}
    findings = repeated_owned_failures("publish-demo", [session("a"), session("b")], files)
    current = {"name": "publish-demo", "content": "Existing instructions", "_editable_bundle_files": files}
    model = AsyncMock()
    model.chat.return_value = (
        '{"action":"improve_skill","rationale":"Repeated delivery failure",'
        '"supporting_session_ids":["a","b"],"edits":['
        '{"path":"run.py","old":"raise ValueError","new":"report ValueError"}]}'
    )
    proposal = await plan_owned_failure(model, "publish-demo", current, findings, call_options={}, trace_kwargs={})
    assert proposal["skill"]["file_changes"][0]["content"].startswith("report ValueError")
    model.chat.return_value = model.chat.return_value.replace('"a","b"', '"a","not-an-input"')
    assert await plan_owned_failure(model, "publish-demo", current, findings, call_options={}, trace_kwargs={}) is None
