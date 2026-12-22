import json
import time
from unittest.mock import Mock

import pytest

from team_skills.evolution.session_processing import independent_session_id
from teamEvolver.client import capture
from teamEvolver.client.http import ApiError
from teamEvolver.client.local import atomic_json, authorize_project, profile_key
from tests.support.client import write_jsonl


@pytest.fixture
def local_capture(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    project = tmp_path / "work"
    project.mkdir()
    root = tmp_path / "transcripts"
    root.mkdir()
    profile = profile_key("test")
    atomic_json(profile / "config.json", {"url": "https://te.example", "tenant": "alpha", "user_id": "alice",
                                          "transcript_roots": {"codex": str(root)}})
    return profile, project, root


def event(source, project, kind="SessionEnd", ident="abc123"):
    return {"session_id": ident, "transcript_path": str(source), "hook_event_name": kind, "cwd": str(project)}


def log_rows(project, start, number):
    rows = [{"type": "session_meta", "payload": {"id": "abc123", "cwd": str(project)}}]
    for i in range(number):
        for k, data in [("task_started", {"turn_id": f"t{i}"}), ("user_message", {"message": f"Prompt {i}"}),
                        ("task_complete", {"turn_id": f"t{i}", "last_agent_message": "Done"})]:
            rows.append({"type": "event_msg", "timestamp": start + i, "payload": {"type": k, **data}})
    return rows


def test_only_new_allowed_project_sessions_and_exact_retry(local_capture):
    profile, project, root = local_capture
    source = root / "rollout.jsonl"
    assert not capture.enqueue("test", "codex", event(source, project))
    authorize_project("test", project, True)
    assert not capture.enqueue("test", "codex", event(source, project.parent))
    assert not capture.enqueue("test", "codex", event(project / "file.jsonl", project))
    start = time.time() + 1
    write_jsonl(source, log_rows(project, start, 1))
    assert capture.enqueue("test", "codex", event(source, project, "Stop"))
    api = Mock()
    assert capture.drain("test", api, now=start) == {"waiting": 1}
    assert capture.enqueue("test", "codex", event(source, project))
    api.request.side_effect = ApiError(0, None)
    counts = capture.drain("test", api, now=start + 30)
    assert counts["TE_UNREACHABLE"] == 1
    first = api.request.call_args.kwargs["body"]
    write_jsonl(source, log_rows(project, start, 2))
    api.request.side_effect = None
    api.request.return_value = (202, {}, {"ingestion_id": "accepted"})
    capture.drain("test", api, now=start + 31)
    assert api.request.call_args.kwargs["body"] == first
    capture.drain("test", api, now=start + 32)
    second = api.request.call_args.kwargs["body"]
    assert second["session_id"] != first["session_id"]
    assert second["turns"][0]["prompt_text"] == "Prompt 1"
    assert independent_session_id(first) == independent_session_id(second)
    assert not list((profile / "capture-inbox").glob("*.json"))


def test_revoke_capture_before_processing_and_no_history(local_capture):
    _, project, root = local_capture
    authorize_project("test", project, True)
    source = write_jsonl(root / "rollout.jsonl", log_rows(project, time.time() - 3600, 1))
    capture.enqueue("test", "codex", event(source, project))
    api = Mock()
    assert capture.drain("test", api, now=time.time() + 100) == {"empty": 1}
    capture.enqueue("test", "codex", event(source, project))
    authorize_project("test", project, False)
    assert capture.drain("test", api, now=time.time() + 100) == {"disabled": 1}
    api.request.assert_not_called()


def test_hooks_install_preserves_other_hooks_and_removes_only_owned(local_capture, tmp_path, monkeypatch):
    _, _, _ = local_capture
    settings = tmp_path / "settings.json"
    original = {"permissions": {"allow": []}, "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "other"}]}]}}
    atomic_json(settings, original)
    monkeypatch.setattr(capture.sys, "argv", [str(tmp_path / "te.pyz")])
    capture.install_hooks("claude-code", "test", scope=settings)
    capture.install_hooks("claude-code", "test", scope=settings)
    updated = json.loads(settings.read_text())
    assert len(updated["hooks"]["Stop"]) == 2
    assert len(updated["hooks"]["SessionEnd"]) == 1
    capture.install_hooks("claude-code", "test", scope=settings, remove=True)
    assert json.loads(settings.read_text()) == original


@pytest.mark.parametrize("scope", ["project", "global"])
def test_harness_watch_uses_only_configured_fresh_plain_jsonl(local_capture, scope):
    profile, project, root = local_capture
    from teamEvolver.client.local import config, set_runtime_capture_scope

    set_runtime_capture_scope("test", "deepseek-harness", scope=scope, project=project)

    cfg = config("test")
    cfg["transcript_roots"]["deepseek-harness"] = str(root)
    cfg["harness_watch_since"] = time.time()
    atomic_json(profile / "config.json", cfg)
    start = int((time.time() + 1) * 1000)
    for sid, created in [("new", start), ("historic", start - 3600_000)]:
        write_jsonl(root / "project" / sid / "session.v4.jsonl", [
            {"type": "session", "version": 4, "id": sid, "cwd": str(project), "createdAt": created},
            {"seq": 0, "type": "turn/start", "time": start, "data": {"turn": 1}},
            {"seq": 1, "type": "user/message", "time": start, "data": {"content": "Task"}},
            {"seq": 2, "type": "assistant/message", "time": start,
             "data": {"message": {"content": [{"type": "text", "text": "Done"}]}}},
            {"seq": 3, "type": "turn/end", "time": start + 1, "data": {"reason": {"kind": "completed"}}},
        ])
    api = Mock()
    api.request.return_value = (202, {}, {"ingestion_id": "accepted"})
    api.request.side_effect = ApiError(0, None)
    assert capture.drain("test", api, quiet=0, now=time.time() + 10)["TE_UNREACHABLE"] == 1
    first = api.request.call_args.kwargs["body"]
    api.request.side_effect = None
    assert capture.drain("test", api, quiet=0, now=time.time() + 4 * 86400) == {"sent": 1}
    assert api.request.call_args.kwargs["body"] == first
    assert api.request.call_args.kwargs["body"]["runtime"] == {"type": "deepseek-harness"}
    assert capture.drain("test", api, quiet=0, now=time.time() + 4 * 86400 + 20) == {}
    assert api.request.call_count == 2


def test_a_resumed_session_stop_is_not_lost_to_older_end_marker(local_capture):
    _, project, root = local_capture
    authorize_project("test", project, True)
    source = write_jsonl(root / "rollout.jsonl", log_rows(project, time.time() + 1, 1))
    capture.enqueue("test", "codex", event(source, project))
    capture.enqueue("test", "codex", event(source, project, "Stop"))
    api = Mock()
    api.request.return_value = (202, {}, {"ingestion_id": "accepted"})
    assert capture.drain("test", api, quiet=0, now=time.time() + 30) == {"superseded": 1, "sent": 1}
    assert api.request.call_count == 1



def test_runtime_specific_opt_in_does_not_enable_other_collectors(local_capture, tmp_path):
    _, project, root = local_capture
    older = tmp_path / "also-allowed"
    older.mkdir()
    authorize_project("test", older, True)
    authorize_project("test", project, True, runtime="codex")
    source = write_jsonl(root / "rollout.jsonl", log_rows(project, time.time() - 3600, 1))
    assert capture.enqueue("test", "codex", event(source, project))
    api = Mock()
    assert capture.drain("test", api, now=time.time() + 100) == {"empty": 1}
    api.request.assert_not_called()
    cfg = capture.config("test")
    cfg["transcript_roots"]["claude-code"] = str(root)
    atomic_json(profile_key("test") / "config.json", cfg)
    assert not capture.enqueue("test", "claude-code", event(source, project))
    assert capture.enqueue("test", "claude-code", event(source, older))
    assert capture.project_rule("test", str(older), runtime="claude-code") is not None
    assert capture.project_rule("test", str(older), runtime="deepseek-harness") is not None
