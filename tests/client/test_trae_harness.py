import base64
import json
import time

import pytest

from team_skills.library.bundle import bundle_tree_sha256
from teamEvolver.client import bundles, reporting, trae_harness
from teamEvolver.client.local import atomic_json, profile_key, set_runtime_capture_scope


def bundle(files, *, version=1, name="workflow"):
    return {"name": name, "skill_id": "skill-01", "version": version, "tree_sha256": bundle_tree_sha256(files),
            "files": [{"path": k, "content_b64": base64.b64encode(v).decode()} for k, v in files.items()]}


def published(name="workflow"):
    content = (b"---\r\nname: 'workflow'\r\ndescription: A workflow\r\nmetadata:\r\n  custom: true\r\n---\r\n"
               + b"Body")
    return {**bundle({"SKILL.md": content}, name=name), "name": name}


@pytest.fixture
def trae_env(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    monkeypatch.setenv("TRAE_CHAT_SESSION_ID", "chat-1")
    skills = tmp_path / "trae-skills"
    monkeypatch.setenv("TRAE_SKILLS_DIR", str(skills))
    harness = tmp_path / "harness"
    monkeypatch.setenv("TRAE_HARNESS_ROOT", str(harness))
    project = tmp_path / "repo"
    project.mkdir()
    cfg = {"url": "http://te.example:52010", "tenant": "pilot", "user_id": "alice", "runtime": "trae",
           "runtimes": ["trae"], "features": {"capture": {"mode": "auto", "scope": "global"}}}
    atomic_json(profile_key("default") / "config.json", cfg)
    set_runtime_capture_scope("default", "trae", scope="global")
    bundles.install("default", skills, [published()])
    return project, harness, skills


def event(kind, data, ident="e"):
    return json.dumps({"event_id": ident, "wire": {"event_type": kind, "data": data}})


def write_events(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        for line in lines:
            stream.write(line + "\n")


def turn_lines(created_ms, *, skill="workflow"):
    return [
        event("metadata", {"session_id": "chat-1", "turn_id": "turn-1", "created_at": created_ms,
                           "user_message_context": {"parsed_query": ["Fix the bug"]}}),
        event("plan_item", {"tool_call_info": {
            "id": "pi_1", "name": "Skill", "params": {"name": skill, "args": "do work"},
            "result": {"status": "success", "error_message": "", "data": {"content": "loaded"}}}}),
        event("plan_item", {"tool_call_info": {
            "id": "pi_2", "name": "Shell", "params": {"command": "pytest -q"},
            "result": {"status": "success", "error_message": "", "data": {"exit_code": 0, "output": "ok"}}}}),
    ]


def test_scan_captures_tool_calls_incrementally(trae_env):
    _, harness, _ = trae_env
    path = harness / "chat-1" / "turn-1.events.jsonl"
    write_events(path, turn_lines(1_800_000_000_000))
    assert trae_harness.scan("default") == {"trae_harness_files": 1}
    turns = trae_harness.load_turns("default", "chat-1")
    assert len(turns) == 1 and [c["name"] for c in turns[0]["tool_calls"]] == ["Skill", "Shell"]
    assert turns[0]["prompts"] == ["Fix the bug"] and turns[0]["created_at_ms"] == 1_800_000_000_000
    assert trae_harness.scan("default") == {}
    write_events(path, [event("plan_item", {"tool_call_info": {
        "id": "pi_3", "name": "Read", "params": {"file_path": "/tmp/x"},
        "result": {"status": "success", "error_message": "", "data": {"content": "x"}}}})])
    assert trae_harness.scan("default") == {"trae_harness_files": 1}
    turns = trae_harness.load_turns("default", "chat-1")
    assert [c["id"] for c in turns[0]["tool_calls"]] == ["pi_1", "pi_2", "pi_3"]


def test_report_supplements_tool_calls_used_and_injected_skills(trae_env):
    project, harness, _ = trae_env
    created = int((time.time() + 5) * 1000)
    write_events(harness / "chat-1" / "turn-1.events.jsonl", turn_lines(created))
    raw = {"turns": [{
        "prompt_text": "Fix the bug", "response_text": "Done",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(created / 1000)),
    }]}
    doc = reporting.build_report(
        raw, runtime="trae", project=project, user="alice", since=0,
        known=bundles.skill_observer("default"), tool_content="text",
        now=created / 1000 + 5, profile="default")
    turn = doc["turns"][0]
    assert [call["function"]["name"] for call in turn["tool_calls"]] == ["Skill", "Shell"]
    assert "pytest -q" in turn["tool_calls"][1]["function"]["arguments"]
    assert turn["tool_results"][1]["tool_call_id"] == "pi_2"
    assert turn["used_skills"] == ["workflow"]
    assert turn["skill_refs"] == [{"name": "workflow", "skill_id": "skill-01", "used": True,
                                   "source": "tool-path", "event_id": "pi_1"}]
    assert turn["injected_skills"] == ["workflow"]


def test_report_keeps_existing_tool_calls_and_honors_omit_policy(trae_env):
    project, harness, _ = trae_env
    created = int((time.time() + 5) * 1000)
    write_events(harness / "chat-1" / "turn-1.events.jsonl", turn_lines(created))
    own = [{"id": "own-1", "type": "function", "function": {"name": "Read", "arguments": "{}"}}]
    raw = {"turns": [{"prompt_text": "Fix the bug", "response_text": "Done",
                      "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(created / 1000)),
                      "tool_calls": own, "tool_results": []}]}
    doc = reporting.build_report(
        raw, runtime="trae", project=project, user="alice", since=0,
        known=bundles.skill_observer("default"), tool_content="omit",
        now=created / 1000 + 5, profile="default")
    assert [call["id"] for call in doc["turns"][0]["tool_calls"]] == ["own-1"]
    assert doc["turns"][0]["tool_calls"][0]["function"]["name"] == "Read"
    assert doc["turns"][0]["tool_results"] == []
    raw = {"turns": [{"prompt_text": "Fix the bug", "response_text": "Done",
                      "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(created / 1000))}]}
    doc = reporting.build_report(
        raw, runtime="trae", project=project, user="alice", since=0,
        known=bundles.skill_observer("default"), tool_content="omit",
        now=created / 1000 + 5, profile="default")
    assert doc["turns"][0]["tool_calls"][0]["function"]["arguments"] == "[omitted by local capture policy]"
