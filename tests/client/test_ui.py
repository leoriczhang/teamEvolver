import json
import threading
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from teamEvolver.client import capture, configure, reporting, ui
from teamEvolver.client.local import ClientError, atomic_json, profile_key, read_json


def test_build_state_redacts_key_and_reports_saved_runtimes(monkeypatch, tmp_path):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    base = profile_key("default")
    atomic_json(base / "config.json", {
        "url": "http://te.example:52010", "tenant": "pilot", "user_id": "alice",
        "runtime": "codex", "runtimes": ["codex", "claude-code"],
        "features": {
            "capture": {"mode": "auto", "scope": "project"},
            "team_skills": {"mode": "manual", "dest": "/tmp/codex", "dests": {"codex": "/tmp/codex"}},
            "evolution": {"contribute": True, "scope": "project"},
        },
    })
    atomic_json(base / "credential.json", {"token": "tevt_secret_value"})
    monkeypatch.setattr(ui.configure, "current_project", lambda explicit: None)
    state = ui.build_state("default")
    assert state["configured"] is True
    assert state["connection"]["has_key"] is True
    assert state["runtimes"] == ["codex", "claude-code"]
    assert state["tool_content"] == "text"
    assert state["features"]["team_skills"]["dests"] == {"codex": "/tmp/codex"}
    assert "tevt_secret_value" not in json.dumps(state)
    assert {item["key"] for item in state["runtime_options"]} == {
        "codex", "claude-code", "deepseek-harness", "trae", "workbuddy", "doubao-work",
        "opencode", "cursor", "qwenwork", "qoder", "hermes-agent", "pi-agent",
        "zcode", "kimi-code",
    }


def test_apply_payload_saves_multiple_runtimes(monkeypatch, tmp_path):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for name in ("TRAE_SKILLS_DIR", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    project = tmp_path / "repo"
    project.mkdir()
    dest_a = tmp_path / "codex-skills"
    dest_b = tmp_path / "claude-skills"
    monkeypatch.setattr(ui, "require_ready", lambda *args, **kwargs: None)
    monkeypatch.setattr(ui, "API", lambda *args, **kwargs: object())
    monkeypatch.setattr(ui.configure, "_verify", lambda *args, **kwargs: {})
    monkeypatch.setattr(ui.configure, "register_agent_user", lambda *args, **kwargs: {
        "registered": True, "created": True, "membership_created": True,
        "password_set": False, "tenant_id": "pilot", "user_id": "alice"})
    monkeypatch.setattr(configure.onboarding, "target_for",
                        lambda a, saved, policy=None, **kwargs: (a.url, a.tenant, None, None))
    hooks = []
    monkeypatch.setattr(capture, "install_hooks",
                        lambda runtime, profile: hooks.append(runtime) or {"runtime": runtime, "action": "installed"})
    worker = SimpleNamespace(call=lambda *a, **k: "started")
    monkeypatch.setattr(configure, "bundles", configure.bundles)
    monkeypatch.setattr(configure.bundles, "fetch", lambda *a, **k: [])
    result = ui.apply_payload("default", {
        "url": "http://te.example:52010", "tenant": "pilot", "user_id": "alice", "key": "tevt_example",
        "runtimes": ["claude-code", "codex"],
        "capture": {"mode": "auto", "scope": "project"},
        "team_skills": {"mode": "manual", "dests": {"codex": str(dest_a), "claude-code": str(dest_b)}},
        "evolution": {"scope": "project"}, "project": str(project), "pull_skills": False,
    }, SimpleNamespace(project=project), start_worker=worker.call)
    assert set(ui.capture_policy("default", runtime="codex")) == {str(project)}
    assert set(ui.capture_policy("default", runtime="claude-code")) == {str(project)}
    assert result["runtimes"] == ["codex", "claude-code"]
    assert hooks == ["codex", "claude-code"]
    cfg = read_json(profile_key("default") / "config.json")
    assert cfg["runtimes"] == ["codex", "claude-code"]
    assert cfg["tool_content"] == "text"
    assert cfg["features"]["team_skills"]["dests"] == {
        "codex": str(dest_a.resolve()), "claude-code": str(dest_b.resolve())}
    assert read_json(profile_key("default") / "credential.json")["token"] == "tevt_example"
    assert (dest_a.resolve() / "te-connect" / "SKILL.md").is_file()
    assert (dest_b.resolve() / "te-connect" / "SKILL.md").is_file()


def test_desktop_channels_configure_and_report_without_hooks(monkeypatch, tmp_path):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "project"
    project.mkdir()
    api = Mock()
    api.request.return_value = (202, {}, {"ingestion_id": "ing-desktop"})
    register = Mock(return_value={"registered": True})
    hook = Mock()
    monkeypatch.setattr(ui, "require_ready", Mock())
    monkeypatch.setattr(ui, "API", Mock(return_value=api))
    monkeypatch.setattr(configure, "_verify", Mock())
    monkeypatch.setattr(configure, "register_agent_user", register)
    monkeypatch.setattr(capture, "install_hooks", hook)

    runtimes = ["workbuddy", "doubao-work"]
    result = ui.apply_payload("default", {
        "url": "https://te.example", "tenant": "pilot", "user_id": "alice", "key": "tevt_example",
        "runtimes": runtimes, "project": str(project),
        "capture": {"mode": "auto", "scope": "project"},
        "team_skills": {"mode": "manual", "dests": {"doubao-work": ""}},
        "pull_skills": False,
    }, SimpleNamespace(project=project), start_worker=Mock())
    assert register.call_args.kwargs["runtimes"] == runtimes
    assert result["hooks"] == [] and result["skill_reporting"] == runtimes
    hook.assert_not_called()
    workbuddy_dir = tmp_path / "home" / ".codebuddy" / "skills"
    assert (workbuddy_dir / "te-connect" / "SKILL.md").is_file()
    assert set(result["skill_entrypoints"]) == {"workbuddy"}
    assert any("上传技能" in step for step in result["next_steps"])
    state = ui.build_state("default", project)
    assert state["features"]["team_skills"]["dests"] == {"workbuddy": str(workbuddy_dir)}
    channels = {row["key"]: row for row in state["runtime_options"]}
    assert channels["workbuddy"]["skill_installed"] is True
    assert channels["doubao-work"]["skill_installed"] is None

    cfg = read_json(profile_key("default") / "config.json")
    other_project = tmp_path / "other-project"
    other_project.mkdir()
    source = tmp_path / "report.json"
    source.write_text(json.dumps({"turns": [{"prompt_text": "Desktop task", "response_text": "Done"}]}))
    for runtime in runtimes:
        receipt = reporting.report_session(api, "default", cfg, runtime=runtime, project=project, source=source)
        assert receipt["receipt"]["ingestion_id"] == "ing-desktop"
        assert api.request.call_args.kwargs["body"]["runtime"] == {"type": runtime}
        with pytest.raises(ClientError, match="not authorized"):
            reporting.report_session(api, "default", cfg, runtime=runtime, project=other_project, source=source)


def test_local_settings_server_requires_token_and_returns_result(monkeypatch, tmp_path):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(ui, "build_state", lambda profile, project=None: {
        "profile": profile, "configured": False, "connection": {}, "runtime_options": [], "features": {}})
    monkeypatch.setattr(ui, "apply_payload", lambda profile, payload, args, start_worker=None: {
        "configured": True, "runtimes": ["codex", "claude-code"]})
    opened = {}

    def fake_open(url, new=2):
        opened["url"] = url
        thread = threading.Thread(target=client, args=(url,))
        thread.start()
        return True

    def client(url):
        parsed = urlsplit(url)
        token = parse_qs(parsed.query)["token"][0]
        origin = f"http://127.0.0.1:{parsed.port}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=5) as response:
            assert response.status == 200
            page = response.read().decode("utf-8")
            assert "Coding Agent" in page and token in page
        request = urllib.request.Request(origin + "/api/state")
        with pytest.raises(urllib.error.HTTPError) as error:
            opener.open(request, timeout=5)
        assert error.value.code == 403
        request = urllib.request.Request(origin + "/api/state", headers={"X-TE-Token": token})
        with opener.open(request, timeout=5) as response:
            assert json.loads(response.read())["profile"] == "default"
        body = json.dumps({"runtimes": ["codex"]}).encode()
        request = urllib.request.Request(origin + "/api/apply", data=body, method="POST",
                                         headers={"X-TE-Token": token, "Content-Type": "application/json"})
        with opener.open(request, timeout=5) as response:
            assert json.loads(response.read())["ok"] is True
        request = urllib.request.Request(origin + "/api/close", data=b"{}", method="POST",
                                         headers={"X-TE-Token": token, "Content-Type": "application/json"})
        with opener.open(request, timeout=5) as response:
            assert json.loads(response.read())["ok"] is True

    monkeypatch.setattr(ui.webbrowser, "open", fake_open)
    result = ui.configure_in_browser(SimpleNamespace(profile="default", project=None))
    assert result["runtimes"] == ["codex", "claude-code"]
    assert "token=" in opened["url"]


def test_local_settings_server_cancel_returns_error(monkeypatch, tmp_path):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(ui, "build_state", lambda *args, **kwargs: {})

    def fake_open(url, new=2):
        parsed = urlsplit(url)
        token = parse_qs(parsed.query)["token"][0]
        origin = f"http://127.0.0.1:{parsed.port}"

        def client():
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            request = urllib.request.Request(origin + f"/api/close?token={token}&applied=0",
                                             data=b"", method="POST")
            opener.open(request, timeout=5).read()

        threading.Thread(target=client).start()
        return True

    monkeypatch.setattr(ui.webbrowser, "open", fake_open)
    with pytest.raises(ClientError, match="cancelled"):
        ui.configure_in_browser(SimpleNamespace(profile="default", project=None))
