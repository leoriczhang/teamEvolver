import base64
import json
import time
from unittest.mock import Mock

import pytest

from team_skills.library.bundle import bundle_tree_sha256
from teamEvolver.client import bundles, capture, reporting
from teamEvolver.client.local import (
    ClientError,
    atomic_json,
    config,
    profile_key,
    set_runtime_capture_scope,
)
from teamEvolver.client.transcripts import Turn
from tests.support.client import write_jsonl


def _bundle(files):
    return {"name": "workflow", "skill_id": "skill-01", "version": 1, "tree_sha256": bundle_tree_sha256(files),
            "files": [{"path": k, "content_b64": base64.b64encode(v).decode()} for k, v in files.items()]}


def test_codex_capture_enriches_tool_calls_used_and_injected_skills(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    project, logs, skills = tmp_path / "project", tmp_path / "codex-logs", tmp_path / "codex-skills"
    project.mkdir()
    logs.mkdir()
    content = b"---\nname: workflow\ndescription: A workflow\n---\nBody\n"
    bundles.install("default", skills, [_bundle({"SKILL.md": content})])
    atomic_json(profile_key("default") / "config.json", {
        "url": "https://te.example", "tenant": "alpha", "user_id": "alice",
        "runtime": "codex", "runtimes": ["codex"],
        "features": {"capture": {"mode": "auto"}, "team_skills": {"dests": {"codex": str(skills)}}},
        "transcript_roots": {"codex": str(logs)},
    })
    set_runtime_capture_scope("default", "codex", scope="project", project=project)
    start = time.time() + 2
    skill_md = skills / "workflow" / "SKILL.md"
    rows = [
        {"type": "session_meta", "payload": {"id": "abc123", "cwd": str(project)}},
        {"type": "event_msg", "timestamp": start, "payload": {"type": "task_started", "turn_id": "t1"}},
        {"type": "event_msg", "timestamp": start, "payload": {"type": "user_message", "message": "Use the skill"}},
        {"type": "response_item", "timestamp": start + 1, "payload": {
            "type": "function_call", "call_id": "c1", "name": "exec_command",
            "arguments": json.dumps({"cmd": f"cat {skill_md}"})}},
        {"type": "response_item", "timestamp": start + 2, "payload": {
            "type": "function_call_output", "call_id": "c1", "output": skill_md.read_text()}},
        {"type": "event_msg", "timestamp": start + 3, "payload": {
            "type": "task_complete", "turn_id": "t1", "last_agent_message": "Done"}},
    ]
    source = write_jsonl(logs / "rollout.jsonl", rows)
    assert capture.enqueue("default", "codex", {
        "session_id": "abc123", "transcript_path": str(source), "hook_event_name": "Stop", "cwd": str(project)})
    api = Mock()
    api.request.return_value = (202, {}, {"ingestion_id": "receipt"})
    assert capture.drain("default", api, quiet=0, now=start + 5) == {"sent": 1}
    turn = api.request.call_args.kwargs["body"]["turns"][0]
    assert turn["tool_calls"][0]["function"]["name"] == "exec_command"
    assert turn["tool_results"][0]["tool_call_id"] == "c1"
    assert turn["used_skills"] == ["workflow"]
    assert turn["skill_refs"][0]["name"] == "workflow"
    assert turn["injected_skills"] == ["workflow"]


def test_skill_tool_accepts_claude_style_argument_and_unknown_runtime_has_no_injected(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    skills = tmp_path / "claude-skills"
    bundles.install("default", skills, [_bundle({"SKILL.md": b"version 1\n"})])
    lookup = bundles.skill_observer("default")
    turn = Turn("t", time.time() + 1, str(tmp_path))
    assert lookup(turn, "Skill", {"skill": "workflow", "args": "run"}, "loaded")["name"] == "workflow"
    assert lookup(turn, "skill_view", {"name": "workflow"}, "loaded")["name"] == "workflow"
    assert bundles.injected_skills("default", "deepseek-harness")(turn) == []


def test_deepseek_default_plain_jsonl_root_is_watched_without_explicit_config(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    project = tmp_path / "project"
    project.mkdir()
    atomic_json(profile_key("default") / "config.json", {
        "url": "https://te.example", "tenant": "alpha", "user_id": "alice",
        "runtime": "deepseek-harness", "runtimes": ["deepseek-harness"],
        "features": {"capture": {"mode": "auto"}},
    })
    set_runtime_capture_scope("default", "deepseek-harness", scope="project", project=project)
    start = int((time.time() + 1) * 1000)
    sid = "dsh1"
    write_jsonl(tmp_path / "dsh" / "sessions" / "project" / sid / "session.v3.jsonl", [
        {"type": "session", "version": 3, "id": sid, "cwd": str(project), "createdAt": start},
        {"seq": 0, "type": "turn/start", "time": start, "data": {"turn": 1}},
        {"seq": 1, "type": "user/message", "time": start, "data": {"content": "Task"}},
        {"seq": 2, "type": "assistant/message", "time": start,
         "data": {"message": {"content": [{"type": "text", "text": "Done"}]}}},
        {"seq": 3, "type": "turn/end", "time": start + 1, "data": {"reason": {"kind": "completed"}}},
    ])
    api = Mock()
    api.request.return_value = (202, {}, {"ingestion_id": "accepted"})
    assert capture.drain("default", api, quiet=0, now=time.time() + 10).get("sent") == 1
    assert api.request.call_args.kwargs["body"]["runtime"] == {"type": "deepseek-harness"}


def test_workbuddy_skill_report_gets_injected_skills_from_configured_dest(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    skills = tmp_path / "codebuddy-skills"
    bundles.install("default", skills, [_bundle({"SKILL.md": b"version 1\n"})])
    project = tmp_path / "project"
    project.mkdir()
    atomic_json(profile_key("default") / "config.json", {
        "url": "https://te.example", "tenant": "alpha", "user_id": "alice",
        "runtime": "workbuddy", "runtimes": ["workbuddy"],
        "features": {"capture": {"mode": "auto"},
                     "team_skills": {"dests": {"workbuddy": str(skills)}}},
    })
    set_runtime_capture_scope("default", "workbuddy", scope="project", project=project)
    from teamEvolver.client import reporting
    doc = reporting.build_report(
        {"turns": [{"prompt_text": "Do it", "response_text": "Done"}]},
        runtime="workbuddy", project=project, user="alice", since=0,
        known=bundles.skill_observer("default"), tool_content="text", profile="default")
    assert doc["turns"][0]["injected_skills"] == ["workflow"]


def test_opencode_snapshot_capture_includes_injected_skills(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    project, skills = tmp_path / "project", tmp_path / "opencode-skills"
    project.mkdir()
    bundles.install("default", skills, [_bundle({"SKILL.md": b"version 1\n"})])
    atomic_json(profile_key("default") / "config.json", {
        "url": "https://te.example", "tenant": "alpha", "user_id": "alice",
        "runtime": "opencode", "runtimes": ["opencode"],
        "features": {"capture": {"mode": "auto"}, "team_skills": {"dests": {"opencode": str(skills)}}},
    })
    set_runtime_capture_scope("default", "opencode", scope="project", project=project)
    now = time.time() + 2
    ident = "ses_injected"
    rows = [
        {"type": "te_opencode_session", "id": ident, "cwd": str(project)},
        {"type": "user", "id": "u1", "time": {"created": now}, "text": "Use skill"},
        {"type": "assistant", "id": "a1", "time": {"created": now + 1}, "finish": "stop",
         "content": [{"type": "text", "text": "Done"}]},
        {"type": "idle", "id": "i1", "time": {"created": now + 2}, "outcome": "succeeded"},
    ]
    assert capture.snapshot("default", "opencode", {"id": ident, "cwd": str(project), "rows": rows})
    api = Mock()
    api.request.return_value = (202, {}, {"ingestion_id": "receipt"})
    assert capture.drain("default", api, quiet=0, now=now + 5) == {"sent": 1}
    turn = api.request.call_args.kwargs["body"]["turns"][0]
    assert turn["injected_skills"] == ["workflow"]


def test_workbuddy_transcript_watch_parses_items_and_enriches_skills(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    project, skills = tmp_path / "project", tmp_path / "wb-skills"
    root = home / ".workbuddy" / "projects"
    project.mkdir()
    bundles.install("default", skills, [_bundle({"SKILL.md": b"version 1\n"})])
    atomic_json(profile_key("default") / "config.json", {
        "url": "https://te.example", "tenant": "alpha", "user_id": "alice",
        "runtime": "workbuddy", "runtimes": ["workbuddy"],
        "features": {"capture": {"mode": "auto"}, "team_skills": {"dests": {"workbuddy": str(skills)}}},
    })
    set_runtime_capture_scope("default", "workbuddy", scope="project", project=project)
    now = time.time() + 2
    ident = "11111111-2222-3333-4444-555555555555"
    skill_md = skills / "workflow" / "SKILL.md"
    rows = [
        {"type": "message", "role": "user", "cwd": str(project), "timestamp": now,
         "content": [{"type": "input_text",
                      "text": "<system-reminder>ctx</system-reminder><user_query>Use the skill</user_query>"}]},
        {"type": "function_call", "name": "Read", "call_id": "c1", "timestamp": now + 1,
         "arguments": json.dumps({"file_path": str(skill_md)})},
        {"type": "function_call_result", "call_id": "c1", "output": skill_md.read_text(), "timestamp": now + 2},
        {"type": "message", "role": "assistant", "cwd": str(project), "timestamp": now + 3,
         "content": [{"type": "output_text", "text": "Done"}]},
    ]
    write_jsonl(root / "-slug" / f"{ident}.jsonl", rows)
    api = Mock()
    api.request.return_value = (202, {}, {"ingestion_id": "receipt"})
    counts = capture.drain("default", api, quiet=0, now=now + 5)
    assert counts.get("sent") == 1
    turn = api.request.call_args.kwargs["body"]["turns"][0]
    assert turn["prompt_text"] == "Use the skill"
    assert turn["response_text"] == "Done"
    assert turn["tool_calls"][0]["function"]["name"] == "Read"
    assert turn["tool_results"][0]["tool_call_id"] == "c1"
    assert turn["used_skills"] == ["workflow"]
    assert turn["injected_skills"] == ["workflow"]


def test_workbuddy_report_session_rejected_when_local_transcripts_present(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    project = tmp_path / "project"
    project.mkdir()
    (home / ".workbuddy" / "projects" / "-slug").mkdir(parents=True)
    atomic_json(profile_key("default") / "config.json", {
        "url": "https://te.example", "tenant": "alpha", "user_id": "alice",
        "runtime": "workbuddy", "runtimes": ["workbuddy"],
        "features": {"capture": {"mode": "auto"}},
    })
    set_runtime_capture_scope("default", "workbuddy", scope="project", project=project)
    source = tmp_path / "report.json"
    source.write_text(json.dumps({"turns": [{"prompt_text": "Task", "response_text": "Done"}]}))
    with pytest.raises(ClientError, match="captured automatically"):
        reporting.report_session(Mock(), "default", config("default"), runtime="workbuddy",
                                 project=project, source=source)
