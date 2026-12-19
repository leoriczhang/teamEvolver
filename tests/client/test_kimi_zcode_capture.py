import json
import time
from unittest.mock import Mock

import pytest

from teamEvolver.client import capture, native_hooks
from teamEvolver.client.local import atomic_json, profile_key, set_runtime_capture_scope
from tests.support.client import write_jsonl


@pytest.fixture
def current_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    monkeypatch.setenv("KIMI_CODE_HOME", str(tmp_path / "kimi"))
    project = tmp_path / "project"
    project.mkdir()
    profile = profile_key("latest")
    atomic_json(profile / "config.json", {
        "url": "http://127.0.0.1:52010", "tenant": "test", "user_id": "alice",
        "runtimes": ["kimi-code", "zcode"], "features": {"capture": {"mode": "auto"}},
    })
    for runtime in ("kimi-code", "zcode"):
        set_runtime_capture_scope("latest", runtime, scope="project", project=project)
    api = Mock()
    api.request.return_value = (202, {}, {"ingestion_id": "receipt"})
    return project, api


def _kimi_turn(key, at, reason="completed"):
    def loop(kind, relative, **fields):
        return {"type": "context.append_loop_event", "time": at + relative,
                "event": {"type": kind, "turnId": str(key), **fields}}

    return [
        {"type": "turn.prompt", "turnId": key, "origin": {"kind": "user"},
         "input": [{"type": "text", "text": f"Question {key}"}], "time": at},
        loop("step.begin", 1),
        loop("tool.call", 2, toolCallId=f"read-{key}", name="Read", args={"path": "SKILL.md"}, uuid=f"c{key}"),
        loop("tool.result", 3, toolCallId=f"read-{key}", parentUuid=f"c{key}", result={"output": "Read result"}),
        loop("step.begin", 4),
        loop("content.part", 5, part={"type": "think", "text": "hidden reasoning"}),
        loop("content.part", 6, part={"type": "text", "text": f"Answer {key}"}),
        loop("step.end", 7, finishReason="end_turn"),
        {"type": "turn.ended", "time": at + 8, "turnId": key, "reason": reason},
    ]


def test_kimi_matches_successful_stop_to_main_local_wire_and_does_not_export_other_turns(current_profile):
    project, api = current_profile
    now = time.time() + 2
    ident = "session_native"
    source = native_hooks.kimi_home() / "sessions" / "wd_work" / ident / "agents" / "main" / "wire.jsonl"
    atomic_json(source.parents[2] / "state.json", {"cwd": str(project), "id": ident,
                                                   "version": 2, "clientKind": "cli"})
    write_jsonl(source, [
        {"agentId": "main", **row} for row in [
            {"type": "environment.set_binding", "environmentId": "local"},
            *_kimi_turn(0, now - 3600), *_kimi_turn(1, now), *_kimi_turn(2, now + 10, "cancelled"),
            *_kimi_turn(3, now + 20),
        ]
    ])
    event = {"session_id": ident, "cwd": str(project), "hook_event_name": "Stop", "turn_id": 1,
             "client_type": "kimi_code_cli", "finish_reason": "completed", "response_text": "Answer 1",
             "transcript_path": str(source)}
    assert not capture.enqueue("latest", "kimi-code", {**event, "client_type": "kimi_code_desktop"})
    assert not capture.enqueue("latest", "kimi-code", {**event, "transcript_path": str(source).replace("main", "sub")})
    assert capture.enqueue("latest", "kimi-code", event)
    assert capture.drain("latest", api, quiet=0, now=now + 35) == {"sent": 1}
    doc = api.request.call_args.kwargs["body"]
    assert doc["runtime"] == {"type": "kimi-code"}
    assert [row["prompt_text"] for row in doc["turns"]] == ["Question 1"]
    assert doc["turns"][0]["tool_results"][0]["tool_call_id"] == "read-1"
    assert "hidden reasoning" not in json.dumps(doc)


def test_zcode_uses_turn_id_and_complete_tool_count_without_persisting_temporary_transcript(current_profile):
    project, api = current_profile
    start = time.time() + 2

    def event(kind, turn, **fields):
        return {"session_id": "sess_native", "turnId": turn, "cwd": str(project),
                "hook_event_name": kind, "timestamp": start, **fields}

    source = str(project / "unrelated.jsonl")
    tool = {"tool_name": "Read", "tool_use_id": "native-tool", "tool_input": {"file_path": "SKILL.md"}}
    turns = [
        event("UserPromptSubmit", "turn-one", prompt="Check the file"),
        event("UserPromptSubmit", "turn-missing", prompt="Missing tool outcome"),
        event("PreToolUse", "turn-one", **tool),
        event("PostToolUse", "turn-one", **tool, tool_response={"content": [{"type": "text", "text": "Tool result"}]}),
        event("Stop", "turn-one", responseText="Checked", toolCallCount=1, transcript_path=source),
        event("Stop", "turn-missing", responseText="Incomplete evidence", toolCallCount=1, transcript_path=source),
    ]
    for row in turns:
        assert capture.enqueue("latest", "zcode", row)
    assert capture.drain("latest", api, quiet=0, now=start + 120) == {"sent": 1, "empty": 1}
    doc = api.request.call_args.kwargs["body"]
    assert doc["runtime"] == {"type": "zcode"}
    assert doc["turns"][0]["prompt_text"] == "Check the file"
    assert doc["turns"][0]["tool_results"][0]["content"] == "Tool result"
    assert not capture.enqueue("latest", "zcode", turns[-2])


@pytest.mark.parametrize("runtime", ["zcode", "kimi-code"])
def test_new_installers_preserve_foreign_hook_and_remove_only_te(tmp_path, monkeypatch, current_profile, runtime):
    monkeypatch.setattr(capture.sys, "argv", [str(tmp_path / "te.pyz")])
    if runtime == "zcode":
        path = tmp_path / "config.json"
        entry = {"type": "process", "command": "my-hook"}
        original = {"runtime": {"debug": True}, "hooks": {"enabled": True, "events": {"Stop": [{"hooks": [entry]}]}}}
        atomic_json(path, original)
    else:
        import tomllib

        path = tmp_path / "config.toml"
        text = '[custom]\nsetting = "kept"\n[[hooks]]\nevent = "Stop"\ncommand = "foreign"\n'
        path.write_text(text)
        original = tomllib.loads(text)
    capture.install_hooks(runtime, "latest", scope=path)
    once = path.read_text()
    capture.install_hooks(runtime, "latest", scope=path)
    assert once == path.read_text()
    capture.install_hooks(runtime, "latest", scope=path, remove=True)
    actual = json.loads(path.read_text()) if runtime == "zcode" else tomllib.loads(path.read_text())
    assert actual == original
