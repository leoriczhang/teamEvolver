import json
import time
from unittest.mock import Mock

import pytest

from teamEvolver.client import capture, native_sessions, reporting
from teamEvolver.client.local import atomic_json, profile_key, set_runtime_capture_scope
from tests.support.client import write_jsonl

RUNTIMES = ["cursor", "hermes-agent", "opencode", "pi-agent", "qoder", "qwenwork"]


@pytest.fixture
def native_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    project, logs = tmp_path / "project", tmp_path / "qoder-transcripts"
    project.mkdir()
    logs.mkdir()
    cfg = {"url": "http://127.0.0.1:52010", "tenant": "test", "user_id": "alice",
           "runtimes": RUNTIMES, "features": {"capture": {"mode": "auto"}},
           "transcript_roots": {"qoder": str(logs)}}
    base = profile_key("native")
    atomic_json(base / "config.json", cfg)
    for runtime in RUNTIMES:
        set_runtime_capture_scope("native", runtime, scope="project", project=project)
    api = Mock()
    api.request.return_value = (202, {}, {"ingestion_id": "receipt"})
    return cfg, project, logs, base, api


def _cursor_events(cwd, generation):
    fields = {"conversation_id": "cursor-conv", "generation_id": generation, "workspace_roots": [str(cwd)]}
    call = {"tool_name": "Read", "tool_use_id": "call-1", "tool_input": {"path": "fixture"}}
    return [{**fields, "hook_event_name": kind, **data} for kind, data in (
        ("beforeSubmitPrompt", {"prompt": "Read the fixture"}),
        ("preToolUse", call),
        ("postToolUse", {**call, "tool_output": "A genuine tool result"}),
        ("afterAgentResponse", {"text": "Read and checked the fixture"}),
        ("stop", {"status": "completed"}),
    )]


def test_cursor_joins_only_complete_authorized_generations_and_dedupes(native_profile):
    _, project, _, base, api = native_profile
    good = _cursor_events(project, "good-generation")
    incomplete = _cursor_events(project, "missing-result")
    cancelled = _cursor_events(project, "cancelled")
    cancelled[-1]["status"] = "aborted"
    unauthorized = _cursor_events(project.parent, "outside")
    for row in [*good, *incomplete[:2], *incomplete[3:], *cancelled]:
        capture.enqueue("native", "cursor", row)
    assert not any(capture.enqueue("native", "cursor", row) for row in unauthorized)

    assert capture.drain("native", api, quiet=0, now=time.time() + 110) == {"sent": 1, "empty": 1}
    body = api.request.call_args.kwargs["body"]
    assert body["runtime"] == {"type": "cursor"}
    turn = body["turns"][0]
    assert turn["response_text"] == "Read and checked the fixture"
    assert turn["tool_results"][0]["tool_call_id"] == turn["tool_calls"][0]["id"] == "call-1"
    for row in good:
        assert not capture.enqueue("native", "cursor", row)
    assert len(list((base / "capture-cursors").glob("*.json"))) == 1


def test_pi_snapshot_only_uses_active_branch_and_skips_history(native_profile):
    _, project, _, base, api = native_profile
    now = time.time() + 3
    ident = "pi-active"
    header = {"type": "session", "id": ident, "cwd": str(project), "te_active_branch": True}

    def msg(key, parent, role, content, at, **extra):
        return {"type": "message", "id": key, "parentId": parent,
                "message": {"role": role, "content": content, "timestamp": at, **extra}}

    rows = [header, msg("old", None, "user", "Historic", now - 3600),
            msg("old-reply", "old", "assistant", "Previous answer", now - 3599, stopReason="stop"),
            msg("active", "old-reply", "user", "New request", now),
            msg("active-answer", "active", "assistant", [{"type": "text", "text": "New answer"},
                {"type": "thinking", "thinking": "private"}], now + 1, stopReason="stop")]

    branch = {"id": ident, "cwd": str(project), "rows": rows}
    fork = msg("side-branch", "old", "user", "Side task", now)
    assert not capture.snapshot("native", "pi-agent", {**branch, "rows": [*rows, fork]})
    assert capture.snapshot("native", "pi-agent", branch)
    assert capture.drain("native", api, quiet=0, now=now + 1) == {"sent": 1}
    body = api.request.call_args.kwargs["body"]
    assert [t["prompt_text"] for t in body["turns"]] == ["New request"]
    assert "private" not in json.dumps(body)
    assert not list((base / "capture-snapshots").glob("*.jsonl"))


def test_opencode_export_requires_durable_success_and_excludes_other_location(native_profile):
    _, project, _, _, api = native_profile
    now = time.time() + 2
    ident = "ses_example"

    def row(kind, key, dt, **fields):
        return {"type": kind, "id": key, "time": {"created": now + dt}, **fields}

    foreign = str(project.parent)
    messages = [
        row("user", "old-prompt", 0, text="Outside"),
        row("assistant", "old-answer", 1, content=[{"type": "text", "text": "Outside"}], finish="stop"),
        row("idle", "old-completion", 2, outcome="succeeded"),
        row("location-switched", "switch", 3, location={"directory": str(project)},
            previous={"location": {"directory": foreign}}),
        row("user", "prompt", 4, text="New user request"),
        row("assistant", "intermediate", 5, finish="tool-calls", content=[
            {"type": "tool", "id": "read-1", "name": "read",
             "state": {"status": "completed", "input": {"path": "probe"}, "content": [
                 {"type": "text", "text": "Read result"}, {"type": "file", "uri": "file://unused"}]}}]),
        row("assistant", "answer", 6, finish="stop", content=[
            {"type": "reasoning", "text": "private"}, {"type": "text", "text": "Final answer"}]),
        row("idle", "completion", 7, outcome="succeeded"),
    ]
    export = {"info": {"id": ident, "location": {"directory": str(project)}, "outcome": "succeeded"},
              "messages": messages}
    assert native_sessions.opencode_export(export, ident, str(project), now + 8) == []
    rows = native_sessions.opencode_export(export, ident, str(project), now)
    assert "private" not in json.dumps(rows)
    assert capture.snapshot("native", "opencode", {"id": ident, "cwd": str(project), "rows": rows})
    assert capture.drain("native", api, quiet=0, now=now + 8) == {"sent": 1}
    actual = api.request.call_args.kwargs["body"]["turns"]
    assert [r["prompt_text"] for r in actual] == ["New user request"]
    assert actual[0]["tool_results"][0]["content"] == "Read result"


def test_qoder_only_reads_configured_transcript_root_and_session_id(native_profile):
    _, project, logs, _, api = native_profile
    now = time.time() + 2
    ident = "Qoder-native-1"
    rows = [{"type": "user", "sessionId": ident, "cwd": str(project), "timestamp": now,
             "uuid": "u", "message": {"content": "Prompt"}},
            {"type": "assistant", "sessionId": ident, "cwd": str(project), "timestamp": now + 1,
             "uuid": "a", "message": {"content": "Completed", "stop_reason": "end_turn"}}]
    source = write_jsonl(logs / "native.jsonl", rows)
    event = {"hook_event_name": "SessionEnd", "transcript_path": str(source), "cwd": str(project),
             "session_id": ident}
    assert not capture.enqueue("native", "qoder", {**event, "transcript_path": str(project / source.name)})
    assert capture.enqueue("native", "qoder", event)
    assert capture.drain("native", api, quiet=0, now=now + 5) == {"sent": 1}
    assert api.request.call_args.kwargs["body"]["runtime"] == {"type": "qoder"}


def test_hermes_uses_single_exported_cli_session_and_retains_tool_pair(native_profile):
    _, project, _, _, api = native_profile
    now = time.time() + 3
    ident = "20261218_smoke"
    export = {"id": ident, "source": "cli", "messages": [
        {"role": "system", "content": "Not visible"},
        {"id": 1, "role": "user", "timestamp": now, "content": "Check the file"},
        {"id": 2, "role": "assistant", "timestamp": now, "tool_calls": [
            {"id": "h1", "function": {"name": "file_read", "arguments": '{"path":"fixture"}'}}]},
        {"id": 3, "role": "tool", "timestamp": now + 1, "tool_call_id": "h1", "content": "Observed result"},
        {"id": 4, "role": "assistant", "timestamp": now + 1, "content": "Done", "reasoning": "Not visible"},
    ]}
    header = {"type": "te_hermes_session", "id": ident, "cwd": str(project)}
    projected = native_sessions.hermes_projection(export)
    assert "Not visible" not in json.dumps(projected)
    child = native_sessions.hermes_projection({**export, "parent_session_id": "another-session"})
    assert not capture.snapshot("native", "hermes-agent", {"id": ident, "cwd": str(project), "rows": [header, child]})
    assert capture.snapshot("native", "hermes-agent", {
        "id": ident, "cwd": str(project), "rows": [header, projected]})
    assert capture.drain("native", api, quiet=0, now=now + 5) == {"sent": 1}
    turn = api.request.call_args.kwargs["body"]["turns"][0]
    assert turn["tool_results"][0]["tool_call_id"] == turn["tool_calls"][0]["id"] == "h1"


def test_qwenwork_desktop_uses_local_scope_and_preserves_override_label(native_profile, tmp_path):
    cfg, project, _, _, api = native_profile
    source = tmp_path / "observed.json"
    atomic_json(source, {"turns": [{"prompt_text": "Summarize these notes", "response_text": "Summary"}]})
    result = reporting.report_session(api, "native", cfg, runtime="qwenwork", project=project, source=source)
    assert result["runtime"] == "qwenwork" and result["receipt"]["ingestion_id"] == "receipt"
    assert api.request.call_args.kwargs["body"]["runtime"] == {"type": "qwenwork"}
