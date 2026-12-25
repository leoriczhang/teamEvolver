import base64
import json
import os
import time
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from team_skills.library.bundle import bundle_tree_sha256
from teamEvolver.client import bundles, capture, doubao_work, reporting
from teamEvolver.client.local import ClientError, atomic_json, config, profile_key, set_runtime_capture_scope
from tests.support.client import write_jsonl


def _bundle(files):
    return {"name": "workflow", "skill_id": "skill-01", "version": 1, "tree_sha256": bundle_tree_sha256(files),
            "files": [{"path": k, "content_b64": base64.b64encode(v).decode()} for k, v in files.items()]}


def _iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace("+00:00", "Z")


def _workspace(home):
    return (home / "Library" / "Application Support" / "LarkShell" / "aha" / "users" / "h1"
            / "doubao" / ".doubao" / "agent_mode" / "workspace")


def _session(workspace, sid, assignment, rows):
    system = workspace / ".sessions" / sid / "agents" / "m_0cwrmIheKtb" / "system"
    system.mkdir(parents=True, exist_ok=True)
    (system / "assignment.md").write_text(assignment, encoding="utf-8")
    write_jsonl(system / "trajectory.jsonl", rows)
    return system.parents[2]


def test_doubao_work_report_merges_trajectory_and_skills(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    workspace = _workspace(home)
    skills = workspace / ".user_skills"
    content = b"---\nname: workflow\ndescription: A workflow\n---\nBody\n"
    bundles.install("default", skills, [_bundle({"SKILL.md": content})])
    atomic_json(profile_key("default") / "config.json", {
        "url": "https://te.example", "tenant": "alpha", "user_id": "alice",
        "runtime": "doubao-work", "runtimes": ["doubao-work"],
        "features": {"capture": {"mode": "auto"}, "team_skills": {"dests": {"doubao-work": str(skills)}}},
    })
    project = home / ".doubao" / "lark-chats" / "2026-12-25" / "new-chat-1"
    project.mkdir(parents=True)
    start = time.time() + 5
    assignment = (f"## [{_iso(start)}] 需求\nfirst prompt\n"
                  f"## [{_iso(start + 60)}] 需求\nsecond prompt\n")
    skill_md = skills / "workflow" / "SKILL.md"
    rows = [
        {"role": "assistant", "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": "Bash", "arguments": {"command": f"cd {project} && ls -la"}}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "Command 'ls -la' exited with code 0. stdout: ok"},
        {"role": "assistant", "content": "first answer"},
        {"role": "user", "content": "second prompt"},
        {"role": "assistant", "tool_calls": [{"id": "c2", "type": "function", "function": {
            "name": "Read", "arguments": {"file_path": str(skill_md)}}}]},
        {"role": "tool", "tool_call_id": "c2",
         "content": "1\t---\n2\tname: workflow\n3\tdescription: A workflow\n4\t---\n5\tBody"},
        {"role": "assistant", "content": "second answer"},
    ]
    session = _session(workspace, "38461099297158658", assignment, rows)
    data = doubao_work.load_session(session, workspace)
    assert data["cwd"] == str(project)
    assert [turn["prompt"] for turn in data["turns"]] == ["first prompt", "second prompt"]
    assert data["turns"][0]["calls"]["c1"][0] == "Bash"
    assert data["turns"][1]["calls"]["c2"][0] == "Read"

    doc = reporting.build_report({
        "session_id": "38461099297158658",
        "turns": [
            {"prompt_text": "first prompt", "response_text": "first answer", "timestamp": _iso(start)},
            {"prompt_text": "second prompt", "response_text": "second answer", "timestamp": _iso(start + 60)},
        ],
    }, runtime="doubao-work", project=project, user="alice", since=0,
        known=bundles.skill_observer("default"), tool_content="text", profile="default")
    first, second = doc["turns"]
    assert first["tool_calls"][0]["function"]["name"] == "Bash"
    assert first["tool_results"][0]["tool_call_id"] == "c1"
    assert second["tool_calls"][0]["function"]["name"] == "Read"
    assert second["used_skills"] == ["workflow"]
    assert second["skill_refs"][0]["name"] == "workflow"
    skills = doc["runtime"]["agent_graph"]["agents"]["main"]["skills"]
    assert skills[0]["version"] == 1
    assert second["injected_skills"] == ["workflow"]


def test_doubao_work_watcher_captures_configured_workspace(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    workspace = _workspace(home)
    skills = workspace / ".user_skills"
    content = b"---\nname: workflow\ndescription: A workflow\n---\nBody\n"
    bundles.install("default", skills, [_bundle({"SKILL.md": content})])
    atomic_json(profile_key("default") / "config.json", {
        "url": "https://te.example", "tenant": "alpha", "user_id": "alice",
        "runtime": "doubao-work", "runtimes": ["doubao-work"],
        "features": {"capture": {"mode": "auto"}, "team_skills": {"dests": {"doubao-work": str(skills)}}},
    })
    project = home / ".doubao" / "lark-chats" / "2026-12-25" / "new-chat-1"
    project.mkdir(parents=True)
    set_runtime_capture_scope("default", "doubao-work", scope="project", project=project)
    start = time.time() + 2
    skill_md = skills / "workflow" / "SKILL.md"
    rows = [
        {"role": "assistant", "tool_calls": [
            {"id": "c1", "type": "function",
             "function": {"name": "Bash", "arguments": {"command": f"cd {project} && ls"}}},
            {"id": "c2", "type": "function",
             "function": {"name": "Read", "arguments": {"file_path": str(skill_md)}}},
        ]},
        {"role": "tool", "tool_call_id": "c1", "content": "Command 'ls' exited with code 0. stdout: ok"},
        {"role": "tool", "tool_call_id": "c2",
         "content": "1\t---\n2\tname: workflow\n3\tdescription: A workflow\n4\t---\n5\tBody"},
        {"role": "assistant", "content": "Done"},
    ]
    _session(workspace, "38461099297158659", f"## [{_iso(start)}] 需求\nUse the skill\n", rows)
    api = Mock()
    api.request.return_value = (202, {}, {"ingestion_id": "receipt"})
    counts = capture.drain("default", api, quiet=0, now=start + 5)
    assert counts.get("sent") == 1
    turn = api.request.call_args.kwargs["body"]["turns"][0]
    assert turn["prompt_text"] == "Use the skill"
    assert [call["function"]["name"] for call in turn["tool_calls"]] == ["Bash", "Read"]
    assert turn["used_skills"] == ["workflow"]
    assert turn["injected_skills"] == ["workflow"]


def test_doubao_work_resolves_cwd_from_indexeddb_and_lark_chats(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    workspace = _workspace(home)
    session = workspace / ".sessions" / "38461099297158660"
    (session / "agents" / "m_1" / "system").mkdir(parents=True)
    folder = str(home / ".doubao" / "lark-chats" / "2026-12-25" / "new-chat-7")
    idb = (home / "Library" / "Application Support" / "LarkShell" / "aha" / "users" / "h1"
           / "profile_explorer" / "IndexedDB" / "ahalet_doubao-chat_0.indexeddb.leveldb")
    idb.mkdir(parents=True)
    (idb / "000003.log").write_bytes(
        b'x"local_conversation_id":"38461099297158660","folder_path":"' + folder.encode() + b'"y')
    assert doubao_work.resolve_cwd(session, workspace) == folder

    other = workspace / ".sessions" / "38461099297158661"
    (other / "agents" / "m_1" / "system").mkdir(parents=True)
    chat = home / ".doubao" / "lark-chats" / "2026-12-24" / "new-chat-2"
    chat.mkdir(parents=True)
    started = time.time() - 10
    os.utime(chat, (started, started))
    assert doubao_work.resolve_cwd(other, workspace, rows=[], meta=[{"start": started}]) == str(chat)


def test_doubao_work_report_session_rejected_when_local_capture_active(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    workspace = _workspace(home)
    workspace.mkdir(parents=True)
    project = home / ".doubao" / "lark-chats" / "2026-12-25" / "new-chat-1"
    project.mkdir(parents=True)
    atomic_json(profile_key("default") / "config.json", {
        "url": "https://te.example", "tenant": "alpha", "user_id": "alice",
        "runtime": "doubao-work", "runtimes": ["doubao-work"],
        "features": {"capture": {"mode": "auto"}},
    })
    set_runtime_capture_scope("default", "doubao-work", scope="project", project=project)
    source = tmp_path / "report.json"
    source.write_text(json.dumps({"turns": [{"prompt_text": "Task", "response_text": "Done"}]}))
    with pytest.raises(ClientError, match="captured automatically"):
        reporting.report_session(Mock(), "default", config("default"), runtime="doubao-work",
                                 project=project, source=source)
