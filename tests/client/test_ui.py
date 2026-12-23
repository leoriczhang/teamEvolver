import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from teamEvolver.client import capture, configure, package_config, reporting, ui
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
    assert state["features"]["capture"] == {"mode": "auto", "scope": "project"}
    assert state["features"]["evolution"] == {"contribute": True, "scope": "project"}
    assert state["tool_content"] == "text"
    assert state["features"]["team_skills"]["dests"] == {"codex": "/tmp/codex"}
    assert "tevt_secret_value" not in json.dumps(state)
    assert {item["key"] for item in state["runtime_options"]} == {
        "codex", "claude-code", "deepseek-harness", "trae", "workbuddy", "doubao-work",
        "opencode", "cursor", "qwenwork", "qoder", "hermes-agent", "pi-agent",
        "zcode", "kimi-code",
    }


@pytest.mark.parametrize("home_name", ["member-one", "member-two"])
def test_new_wizard_defaults_resolve_against_the_running_users_home(monkeypatch, tmp_path, home_name):
    home = tmp_path / home_name
    home.mkdir()
    (home / ".trae" / "skills").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("TRAE_SKILLS_DIR", raising=False)
    state = ui.build_state("default")
    assert state["runtimes"] == ["trae", "codex", "doubao-work"]
    assert state["tool_content"] == "text"
    assert state["features"] == {
        "capture": {"mode": "auto", "scope": "global"},
        "team_skills": {"mode": "auto", "dests": {}},
        "evolution": {"contribute": True, "scope": "global"},
    }
    paths = {row["key"]: row["dest"] for row in state["runtime_options"]}
    assert Path(paths["trae"]).expanduser() == home / ".trae" / "skills"
    assert Path(paths["codex"]).expanduser() == home / ".agents" / "skills"
    assert paths["doubao-work"] == ""
    override = tmp_path / "chosen-trae-skills"
    monkeypatch.setenv("TRAE_SKILLS_DIR", str(override))
    trae = next(row for row in ui.build_state("default")["runtime_options"] if row["key"] == "trae")
    assert trae["dest"] == str(override)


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


def test_prefilled_package_joins_separate_tenant_without_typing_key(monkeypatch, tmp_path):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    local = profile_key("default")
    shared = tmp_path / "shared-skills"
    existing = {
        "url": "https://another.example", "tenant": "other", "user_id": "alice",
        "features": {"team_skills": {"mode": "auto", "dests": {"codex": str(shared)}}},
    }
    atomic_json(local / "config.json", existing)
    atomic_json(local / "credential.json", {"token": "tevt_existing"})
    args = SimpleNamespace(profile="default", onboarding_bundle={
        "url": "https://te.example", "tenant": "fde", "tenant_name": "FDE Team",
        "key": "tevt_bundled", "fingerprint": "a" * 64,
    })
    package_config.configure_connection(args)
    assert args.profile == "fde"
    state = ui._settings_state(args.profile, args)
    assert state["bundled_tenant"] == "FDE Team"
    assert state["connection"]["url"] == "https://te.example"
    assert state["connection"]["tenant"] == "fde"
    assert not state["connection"]["user_id"] and "tevt_bundled" not in json.dumps(state)
    manual_state = ui._settings_state("fresh", SimpleNamespace())
    assert "bundled_tenant" not in manual_state and not manual_state["connection"]["url"]

    monkeypatch.setattr(configure.discovery, "pinned_certificate", Mock(return_value="pinned-cert"))
    monkeypatch.setattr(ui, "require_ready", Mock())
    monkeypatch.setattr(ui, "API", Mock())
    monkeypatch.setattr(configure, "_verify", Mock())
    register = Mock(return_value={"registered": True})
    monkeypatch.setattr(configure, "register_agent_user", register)
    passwords = {"account_password": "fixture-password", "confirm_password": "fixture-password"}
    with pytest.raises(configure.AgentUserIdError, match="请填写 Agent 用户 ID"):
        ui.apply_payload(args.profile, {"user_id": " ", "runtimes": ["doubao-work"], **passwords}, args)
    with pytest.raises(configure.AgentAccountError, match="请设置"):
        ui.apply_payload(args.profile, {"user_id": "bob", "runtimes": ["codex"]}, args)
    with pytest.raises(configure.AgentAccountError, match="两次"):
        ui.apply_payload(args.profile, {
            "user_id": "bob", "runtimes": ["codex"], **passwords, "confirm_password": "does-not-match",
        }, args)
    register.assert_not_called()
    monkeypatch.setattr(configure.bundles, "fetch", Mock(return_value=[
        {"name": "workflow", "state": "installed", "local_name": "workflow-fde"},
    ]))
    result = ui.apply_payload(args.profile, {
        "user_id": "bob", "runtimes": ["codex"], **passwords,
        "team_skills": {"mode": "manual", "dests": {"codex": str(shared)}},
    }, args)
    assert result["connection"]["user_id"] == "bob"
    assert result["features"]["team_skills"]["dests"]["codex"] == str(shared)
    assert any("workflow-fde" in message for message in result["skill_aliases"])
    assert register.call_args.kwargs["new_member"] is True
    assert register.call_args.kwargs["password"] == passwords["account_password"]
    installed_state = ui._settings_state(args.profile, SimpleNamespace())
    assert installed_state["configured"] and "bundled_tenant" not in installed_state
    assert installed_state["connection"]["tenant_name"] == "FDE Team"
    assert installed_state["connection"]["user_id"] == "bob"
    ui.API.assert_called_once_with("https://te.example", "fde", token="tevt_bundled", certificate="pinned-cert")
    configure.discovery.pinned_certificate.assert_called_once_with("https://te.example", "a" * 64)
    assert read_json(profile_key("fde") / "credential.json") == {"token": "tevt_bundled"}
    assert passwords["account_password"] not in (profile_key("fde") / "config.json").read_text()
    assert read_json(local / "config.json") == existing
    assert read_json(local / "credential.json") == {"token": "tevt_existing"}
    with pytest.raises(configure.AgentUserIdError, match="此前保存"):
        ui.apply_payload(args.profile, {"user_id": "other-member", "runtimes": ["trae"]}, args)
    ui.apply_payload(args.profile, {"user_id": "bob", "runtimes": ["trae"]}, args)
    assert register.call_args.kwargs["new_member"] is False


def test_internal_http_package_supports_signup_and_existing_account_binding():
    api = Mock(url="http://te.example")
    api.request.return_value = (200, {}, {
        "registered": True, "created": True, "membership_created": True, "password_set": True,
    })
    signup = configure.register_agent_user(api, "alice", new_member=True, password="secret-for-test")
    assert signup["password_set"] and signup["created"]
    api.request.assert_called_once_with("POST", "/internal/agents/users/signup",
                                       body={"user_id": "alice", "password": "secret-for-test"})
    api.request.reset_mock()
    api.request.return_value = (200, {}, {"registered": True, "created": False, "tenant_id": "pilot"})
    result = configure.register_agent_user(api, "alice", account_password="secret-for-test")
    api.request.assert_called_once_with("POST", "/internal/agents/users/bind",
                                       body={"user_id": "alice", "password": "secret-for-test"})
    assert result["created"] is False
    assert "secret-for-test" not in json.dumps(result)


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
    setup = result["completion_setup"]["tools"]
    assert setup["workbuddy"]["state"] == "rule_written"
    assert setup["doubao-work"]["state"] == "agent_setup"
    assert setup["doubao-work"]["skill_import"] == "verify_in_app"
    state = ui.build_state("default", project)
    assert state["features"]["team_skills"]["dests"] == {"workbuddy": "~/.codebuddy/skills"}
    assert read_json(profile_key("default") / "config.json")["features"]["team_skills"]["dests"] == {
        "workbuddy": str(workbuddy_dir.resolve())
    }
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
        "configured": True, "profile": profile, "runtimes": ["codex", "claude-code"],
        "completion_setup": {"instruction": "agent-only"}})
    monkeypatch.setattr(ui, "start_local_settings", lambda profile: f"http://127.0.0.1:17643/?profile={profile}")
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
            assert "连接你的 Agent" in page and token in page
        request = urllib.request.Request(origin + "/api/state")
        with pytest.raises(urllib.error.HTTPError) as error:
            opener.open(request, timeout=5)
        assert error.value.code == 403
        request = urllib.request.Request(origin + "/api/state", headers={"X-TE-Token": token})
        with opener.open(request, timeout=5) as response:
            assert json.loads(response.read())["profile"] == "default"
        request = urllib.request.Request(origin + "/api/state?profile=second", headers={"X-TE-Token": token})
        with opener.open(request, timeout=5) as response:
            assert json.loads(response.read())["profile"] == "second"
        body = json.dumps({"profile": "second", "runtimes": ["codex"]}).encode()
        request = urllib.request.Request(origin + "/api/apply", data=body, method="POST",
                                         headers={"X-TE-Token": token, "Content-Type": "application/json"})
        with opener.open(request, timeout=5) as response:
            state = json.loads(response.read())
            assert state["ok"] is True and state["state"]["profile"] == "second"
            assert "completion_setup" not in state["result"]
            assert state["local_page"] == "http://127.0.0.1:17643/?profile=second"
        request = urllib.request.Request(origin + "/api/close", data=b"{}", method="POST",
                                         headers={"X-TE-Token": token, "Content-Type": "application/json"})
        with opener.open(request, timeout=5) as response:
            assert json.loads(response.read())["ok"] is True

    monkeypatch.setattr(ui.webbrowser, "open", fake_open)
    result = ui.configure_in_browser(SimpleNamespace(profile="default", project=None))
    assert result["runtimes"] == ["codex", "claude-code"]
    assert result["profile"] == "second"
    assert result["completion_setup"]["instruction"] == "agent-only"
    assert "token=" in opened["url"]


def test_persistent_settings_address_requires_pairing_and_stays_open(monkeypatch, tmp_path):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path))
    token = ui._settings_token()
    assert ui._settings_token() == token
    handler = ui._handler_factory("default", SimpleNamespace(), token, None, {}, None, persistent=True)
    with ui.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        base = f"http://127.0.0.1:{server.server_port}"
        credentials = {"X-TE-Token": token}
        try:
            with opener.open(base, timeout=2) as response:
                assert token.encode() not in response.read()
            for request in (
                urllib.request.Request(base + "/api/state"),
                urllib.request.Request(base + "/api/state", headers={**credentials, "Host": "untrusted.invalid"}),
                urllib.request.Request(base + "/api/state", headers={**credentials, "Origin": "https://other.test"}),
                urllib.request.Request(base + "/api/close", data=b"{}", headers=credentials),
            ):
                with pytest.raises(urllib.error.HTTPError) as err:
                    opener.open(request, timeout=2)
                assert err.value.code == 403
            monkeypatch.setattr(ui, "LOCAL_PORT", server.server_port)
            assert ui._settings_running(token)
            assert not ui._settings_running("incorrect-token")
        finally:
            server.shutdown()
            thread.join()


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
