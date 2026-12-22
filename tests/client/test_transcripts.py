import json
from datetime import datetime, timezone
from pathlib import Path

from teamEvolver.client import transcripts
from tests.support.client import write_jsonl


def test_clean_redacts_keys_and_secrets_in_user_queries():
    raw = (
        "please use my key: my-secret-value and TE_KEY=tevt_secret1234567890\n"
        "我的key是9f8e7d6c5b4a，ARK_API_KEY=\"ark-value-987654321\"\n"
        "Authorization: Basic dXNlcjpwYXNz token是tok_abcdef123456\n"
        "https://user:pass@example.com/path?api_key=querysecret\n"
        "OPENAI_API_KEY='sk-abcdefghijklmnop' 密码：hunter2\n"
        "MONKEY=banana and keychain=keep"
    )
    cleaned = transcripts.clean(raw)
    for secret in (
        "my-secret-value", "tevt_secret1234567890", "9f8e7d6c5b4a",
        "ark-value-987654321", "dXNlcjpwYXNz", "tok_abcdef123456",
        "user:pass", "querysecret", "sk-abcdefghijklmnop", "hunter2",
    ):
        assert secret not in cleaned
    assert "MONKEY=banana" in cleaned and "keychain=keep" in cleaned
    assert cleaned.count("[redacted]") >= 9


def test_clean_keeps_code_snippets_and_placeholders():
    raw = (
        "api_key = os.environ.get(\"OV_API_KEY\")\n"
        "if not api_key:\n        raise ValueError(\"missing\")\n"
        "result_key = \"native_speech_result\"\n"
        "TTS_API_KEY=<set>\n"
        "请求令牌：`GET user:42`"
    )
    assert transcripts.clean(raw) == raw


def test_codex_uses_completed_turns_and_real_user_events(tmp_path):
    stamp = "2026-12-16T01:00:00+00:00"

    def event(kind, **fields):
        return {"timestamp": stamp, "type": "event_msg", "payload": {"type": kind, **fields}}

    path = write_jsonl(tmp_path / "rollout.jsonl", [
        {"type": "session_meta", "payload": {"id": "codex-123", "cwd": str(tmp_path)}},
        event("task_started", turn_id="t1"),
        {"type": "response_item", "payload": {"type": "message", "role": "user", "content": "injected"}},
        event("user_message", message="Fix the slow test. TEST_API_KEY=abcd5678"),
        {"type": "response_item", "payload": {"type": "function_call", "call_id": "c1", "name": "exec_command",
                                              "arguments": '{"cmd":"pytest"}'}},
        {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "c1",
                                              "output": "Process exited with code 1\nOutput: test failed"}},
        event("agent_message", message="Tests passed", phase="final_answer"),
        event("task_complete", turn_id="t1", last_agent_message="Tests passed"),
        event("task_started", turn_id="still-running"),
        event("user_message", message="incomplete"),
    ])
    turns = transcripts.parse(path, "codex", "codex-123")
    assert len(turns) == 1
    payload = transcripts.envelope("codex", "codex-123", "alice", turns)
    data = json.dumps(payload)
    assert all(secret not in data for secret in ("injected", "incomplete", "abcd5678"))
    tool = payload["turns"][0]["tool_results"][0]
    assert "test failed" in tool["content"] and "[omitted" not in tool["content"]
    assert payload["turns"][0]["tool_calls"][0]["function"]["arguments"] == '{"cmd":"pytest"}'
    assert tool["has_error"] and tool["tool_name"] == "exec_command"
    assert payload["business_time"] == stamp
    assert transcripts.parse(path, "codex", "different") == []


def test_claude_joins_tool_results_to_call_without_turn_inflation(tmp_path):
    def row(role, content, ident, **extra):
        return {"timestamp": "2026-12-16T01:05:00Z", "sessionId": "claude-123", "type": role,
                "cwd": str(tmp_path), "uuid": ident, "message": {"content": content}, **extra}

    path = write_jsonl(tmp_path / "claude-123.jsonl", [
        row("user", "Prompt", "u1"),
        row("assistant", [{"type": "tool_use", "name": "Read", "id": "r1", "input": {"file_path": "SKILL.md"}}], "a1"),
        row("user", [{"type": "tool_result", "tool_use_id": "r1", "content": "text result"}], "r1"),
        row("assistant", [], "a2", message={"model": "answer-model", "content": [{"type": "text", "text": "Done"}]}),
        row("user", "Ignore sidechain", "s1", isSidechain=True),
        row("user", "Unfinished prompt", "u2"),
    ])
    turns = transcripts.parse(path, "claude-code", "claude-123")
    assert [(turn.key, turn.response, list(turn.results)) for turn in turns] == [("u1", "Done", ["r1"])]
    assert transcripts.envelope("claude-code", "claude-123", "alice", turns)["turns"][0]["models"] == ["answer-model"]


def test_harness_does_not_upload_synthetic_input_or_fork_prefix(tmp_path):
    start = 1797402300000

    def record(seq, kind, **data):
        return {"seq": seq, "type": kind, "time": start + seq, "data": data}

    path = write_jsonl(tmp_path / "dsh.jsonl", [
        {"header": {"id": "dsh1", "cwd": str(tmp_path), "isSeeded": True}},
        record(0, "turn/start", turn=1),
        record(1, "user/message", content=[{"type": "text", "text": "inherited"}]),
        record(2, "session/end-seed", inherited=True),
        record(3, "turn/start", turn=2),
        record(4, "user/message", content=[{"type": "text", "text": "human"}]),
        record(5, "user/message", source={"kind": "inject"}, content=[{"type": "text", "text": "synthetic"}]),
        record(6, "assistant/message", message={"content": [{"type": "text", "text": "result"}]}),
        record(7, "turn/end", turn=2, reason={"kind": "completed"}),
    ])
    turns = transcripts.parse(path, "deepseek-harness", "dsh1")
    assert [(turn.prompts, turn.response) for turn in turns] == [(["human"], "result")]
    assert datetime.fromtimestamp(turns[0].start, timezone.utc).year == 2026


def test_selected_import_replaces_identity_and_ignores_attachment_and_claims():
    raw = {"schema_version": "teamevolver.agent-session.v2", "protocol_version": "2.0",
           "session_id": "external", "business_time": "2026-12-16T12:05:00Z", "runtime": {"type": "other-agent"},
           "runtime_context": {"user_id": "bob"}, "source_materials": [{"secret": "do not upload"}],
           "turns": [{"prompt_text": "Task", "response_text": "Answer", "used_skills": ["unverified"]}]}
    result = transcripts.import_envelope(raw, "alice", "omit")
    assert result["runtime_context"]["user_id"] == "alice"
    assert "source_materials" not in result
    assert "used_skills" not in result["turns"][0]
    assert "unverified" not in json.dumps(result)


def test_allowlist_requires_every_observed_path_inside_project(tmp_path):
    project = tmp_path / "proj"
    turn = transcripts.Turn("t", 5, str(project), ["prompt"], "done", completed=6)
    assert transcripts.project_turns([turn], project, 4) == [turn]
    assert transcripts.project_turns([turn], project, 6) == []
    turn.paths.add(str(Path(str(project) + "-neighbor")))
    assert transcripts.project_turns([turn], project, 4) == []


def test_current_codex_user_and_final_assistant_items(tmp_path):
    def row(kind, **payload):
        return {"type": "event_msg", "timestamp": "2026-12-16T01:00:00Z",
                "payload": {"type": kind, "turn_id": "t1", **payload}}

    path = write_jsonl(tmp_path / "rollout.jsonl", [
        {"type": "session_meta", "payload": {"id": "current-codex", "cwd": str(tmp_path)}},
        row("task_started"),
        row("item_completed", item={"type": "UserMessage", "content": [{"type": "text", "text": "Run tests"}]}),
        row("item_completed", item={"type": "AgentMessage", "phase": "final_answer",
                                    "content": [{"type": "Text", "text": "All pass"}]}),
        row("task_complete"),
    ])
    turns = transcripts.parse(path, "codex", "current-codex")
    assert [(turn.prompts, turn.response) for turn in turns] == [(["Run tests"], "All pass")]
