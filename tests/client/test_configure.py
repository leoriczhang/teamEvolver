import io
import json
from unittest.mock import Mock

import pytest

from teamEvolver.client import __main__ as cli
from teamEvolver.client import capture, configure
from teamEvolver.client.local import (
    ClientError,
    capture_global_policy,
    capture_policy,
    profile_key,
    project_rule,
    read_json,
    runtime_capture_policy,
)


def test_workbuddy_rule_is_user_scoped_and_respects_local_edits(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / ".codebuddy/skills"
    rule = configure.desktop_reporting_rule("workbuddy", "dev", root, enabled=True)
    assert rule == tmp_path / ".codebuddy/rules/te-connect-dev.md"
    assert "Task completion reporting" in rule.read_text()
    assert configure.has_desktop_reporting_rule("workbuddy", "dev", root)
    _, legacy = configure._desktop_rule_bodies("workbuddy", "dev")
    rule.write_bytes(legacy)
    assert configure.has_desktop_reporting_rule("workbuddy", "dev", root)
    configure.desktop_reporting_rule("workbuddy", "dev", root, enabled=False)
    assert not rule.exists()
    rule.write_text("my rules")
    with pytest.raises(ClientError, match="保留"):
        configure.desktop_reporting_rule("workbuddy", "dev", root, enabled=True)
    assert rule.read_text() == "my rules"
    assert not configure.has_desktop_reporting_rule("workbuddy", "dev", root)


class FakePrompts:
    def __init__(self, answers):
        self.answers = list(answers)
        self.output = []

    def write(self, text):
        self.output.append(text)

    def _next(self, default=None):
        value = self.answers.pop(0)
        return default if value == "" else value

    def text(self, label, default="", *, secret=False):
        return self._next(default)

    def secret(self, label):
        return self._next("")

    def choice(self, label, options, default=0):
        return self._next(options[default][0])

    def multi_choice(self, label, options, defaults=()):
        value = self._next(",".join(defaults))
        tokens = {item.strip() for item in str(value).replace("，", ",").split(",") if item.strip()}
        if tokens & {"all", "全部", "*"}:
            return [key for key, _ in options]
        return [key for key, _ in options if key in tokens]

    def confirm(self, label, default=True):
        value = self.answers.pop(0)
        return default if value == "" else value


@pytest.fixture
def wizard_env(monkeypatch, tmp_path):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for name in ("TRAE_SKILLS_DIR", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    project = tmp_path / "repo"
    project.mkdir()
    monkeypatch.setattr(configure, "current_project", lambda explicit: project if explicit is None else project)
    monkeypatch.setattr(configure.onboarding, "target_for",
                        lambda a, saved, policy=None, **kwargs: (a.url, a.tenant, None, None))
    monkeypatch.setattr(configure, "require_ready", Mock())
    monkeypatch.setattr(configure, "API", Mock(return_value=object()))
    monkeypatch.setattr(configure, "_verify", Mock())
    monkeypatch.setattr(configure, "register_agent_user",
                        Mock(return_value={"registered": True, "created": True, "membership_created": True,
                                           "password_set": False, "tenant_id": "test", "user_id": "alice"}))
    return project


def run_configure(monkeypatch, answers, **kwargs):
    args = configure.SimpleNamespace(profile="default", project=kwargs.get("project"),
                                     certificate=None, fingerprint=None)
    prompts = FakePrompts(answers)
    start_worker = kwargs.get("start_worker") or Mock(return_value="started")
    result = configure.configure(args, prompts=prompts, start_worker=start_worker)
    return result, prompts, start_worker


def test_guided_setup_saves_capabilities_and_scopes_capture(monkeypatch, tmp_path, wizard_env):
    project = wizard_env
    dest = tmp_path / "skills"
    hook = Mock(return_value={"runtime": "codex", "action": "installed"})
    fetch = Mock(return_value=[{"name": "demo", "state": "installed"}])
    monkeypatch.setattr(capture, "install_hooks", hook)
    monkeypatch.setattr(configure.bundles, "fetch", fetch)
    worker = Mock(return_value="started")
    result, prompts, _ = run_configure(monkeypatch, [
        "TE_URL=https://te.example", "TE_TENANT=test", "alice", "tevt_example",
        "codex", "auto", "project", "manual", str(dest), "project", True, True,
    ], start_worker=worker)
    assert result["configured"] is True
    assert result["capture_scope"] == "project"
    assert result["team_skills"] == [{"name": "demo", "state": "installed"}]
    cfg = read_json(profile_key("default") / "config.json")
    assert cfg["runtime"] == "codex"
    assert cfg["runtimes"] == ["codex"]
    assert cfg["tool_content"] == "text"
    assert cfg["features"] == {
        "capture": {"mode": "auto", "scope": "project"},
        "team_skills": {"mode": "manual", "dest": str(dest.resolve()),
                        "dests": {"codex": str(dest.resolve())}},
        "evolution": {"contribute": True, "scope": "project"},
    }
    assert read_json(profile_key("default") / "credential.json") == {"token": "tevt_example"}
    assert set(capture_policy("default", runtime="codex")) == {str(project)}
    hook.assert_called_once_with("codex", "default")
    worker.assert_called_once_with("default", require_runtime_scope=True)
    fetch.assert_called_once()
    assert "tevt_example" not in json.dumps(result)
    status = cli.status(type("Args", (), {"profile": "default"})())
    assert status["configured"] is True
    assert status["features"]["capture"] == {"mode": "auto", "scope": "project"}
    assert "tevt_example" not in json.dumps(status)


@pytest.mark.parametrize("scope", ["project", "global"])
def test_resave_keeps_continuous_capture_grant(monkeypatch, wizard_env, scope):
    monkeypatch.setattr(capture, "install_hooks", Mock(return_value={}))
    monkeypatch.setattr(configure.bundles, "install_entrypoint", Mock(return_value=[]))
    runtimes = ["codex", "deepseek-harness"]
    def save(at, *, mode="auto", user="alice", policy="text"):
        monkeypatch.setattr(configure.time, "time", lambda: at)
        previous = read_json(profile_key("default") / "config.json", {})
        configure.apply_profile(
            "default", previous, url="https://te.example", tenant="fde_team", user_id=user,
            certificate=None, key="test", runtimes=runtimes, project=wizard_env, api=None,
            features={"capture": {"mode": mode, "scope": scope}, "team_skills": {"mode": "off"}},
            start_worker=Mock(), tool_content=policy)
        return [project_rule("default", str(wizard_env), runtime=r) for r in runtimes]

    original = save(100)
    assert original == [(str(wizard_env), 100)] * 2
    assert save(200, policy="omit") == original
    assert save(300, user="bob") == [(str(wizard_env), 300)] * 2
    assert save(400, mode="off", user="bob") == [None, None]
    assert save(500, user="bob") == [(str(wizard_env), 500)] * 2


def test_global_scope_and_auto_team_skills(monkeypatch, wizard_env):
    dest = "/tmp/team-skills"
    fetch = Mock(return_value=[])
    monkeypatch.setattr(capture, "install_hooks", Mock(return_value={"action": "installed"}))
    monkeypatch.setattr(configure.bundles, "fetch", fetch)
    worker = Mock(return_value="started")
    result, _, _ = run_configure(monkeypatch, [
        "https://te.example", "test", "alice", "tevt_example",
        "claude-code", "auto", "global", "auto", dest, "global", True, True,
    ], start_worker=worker)
    assert result["capture_scope"] == "global"
    assert capture_policy("default", runtime="claude-code") == {}
    assert "claude-code" in capture_global_policy("default")
    assert project_rule("default", str(wizard_env), runtime="claude-code") is not None
    assert result["features"]["team_skills"]["mode"] == "auto"
    worker.assert_called_once()
    fetch.reset_mock()
    state = configure.bundles.sync_configured("default", object(), now=1e12)
    fetch.assert_called_once()
    assert state["last_success"] == 1e12
    assert read_json(profile_key("default") / "skills-sync.json")["last_success"] == 1e12


def test_deepseek_harness_auto_capture_uses_skill_reporting(monkeypatch, wizard_env):
    monkeypatch.setattr(configure.bundles, "fetch", Mock(return_value=[]))
    result, _, _ = run_configure(monkeypatch, [
        "https://te.example", "test", "alice", "tevt_example",
        "deepseek-harness", "auto", "project", "off", "none", True,
    ])
    assert result["features"]["capture"] == {"mode": "auto", "scope": "project"}
    assert result["skill_reporting"] == ["deepseek-harness"]
    setup = result["completion_setup"]
    assert setup["tools"]["deepseek-harness"]["state"] == "agent_setup"
    assert "Task completion reporting" in setup["instruction"]
    assert result["capture_scope"] == "project"
    assert set(capture_policy("default", runtime="deepseek-harness")) == {str(wizard_env)}


def test_prompts_accept_labeled_plaintext_pastes():
    prompts = configure.Prompts(io.StringIO("TE_KEY=tevt_labeled\n"), io.StringIO())
    assert prompts.secret("租户 Key") == "tevt_labeled"
    prompts = configure.Prompts(io.StringIO("TE_TENANT=pilot\n"), io.StringIO())
    assert prompts.text("租户 ID") == "pilot"


def test_self_register_agent_user_success_and_errors():
    api = Mock()
    api.request.return_value = (200, {}, {
        "registered": True, "created": True, "membership_created": True, "password_set": True,
        "tenant_id": "pilot", "user": {}})
    assert configure.register_agent_user(api, "zpk", password="self-serve-pass",
                                          runtimes=["codex", "trae"], project="repo",
                                          username="local-user", machine="host-a") == {
        "registered": True, "created": True, "membership_created": True, "password_set": True,
        "tenant_id": "pilot", "user_id": "zpk"}
    api.request.assert_called_once_with(
        "POST", "/internal/agents/users/register",
        body={"user_id": "zpk", "password": "self-serve-pass", "runtimes": ["codex", "trae"],
              "project": "repo", "username": "local-user", "machine": "host-a"})
    from teamEvolver.client.http import ApiError

    api.request.side_effect = ApiError(404, None)
    assert configure.register_agent_user(api, "zpk")["skipped"] is True
    api.request.side_effect = ApiError(403, {"detail": "MEMBERSHIP_DISABLED"})
    with pytest.raises(ClientError, match="成员资格已被停用"):
        configure.register_agent_user(api, "zpk")
    api.request.side_effect = ApiError(403, {"detail": "USER_DISABLED"})
    with pytest.raises(ClientError, match="用户已被停用"):
        configure.register_agent_user(api, "zpk")


def test_trae_only_auto_capture_uses_skill_reporting_and_installs_skill(monkeypatch, wizard_env, tmp_path):
    monkeypatch.setattr(configure.bundles, "fetch", Mock(return_value=[]))
    result, _, _ = run_configure(monkeypatch, [
        "https://te.example", "test", "alice", "tevt_example",
        "trae", "auto", "project", "off", "none", True,
    ])
    assert result["runtimes"] == ["trae"]
    assert result["features"]["capture"] == {"mode": "auto", "scope": "project"}
    assert result["skill_reporting"] == ["trae"]
    assert result["capture_scope"] == "project"
    assert result["skill_entrypoints"]["trae"]["state"] == "installed"
    assert set(capture_policy("default", runtime="trae")) == {str(wizard_env)}
    assert (tmp_path / "home/.trae-cn/skills/te-connect/SKILL.md").is_file()
    assert result["features"]["team_skills"] == {"mode": "off", "dest": "", "dests": {}}
    cfg = read_json(profile_key("default") / "config.json")
    assert cfg["runtimes"] == ["trae"]
    status = cli.status(type("Args", (), {"profile": "default"})())
    assert status["skill_reporting"] == ["trae"]
    rule = status["completion_setup"]["tools"]["trae"]
    assert rule["state"] == "rule_written"
    assert rule["rule"] == str(tmp_path / "home/.trae-cn/user_rules/te-connect-default.md")
    assert status["installed_team_skills"] == []


def test_multi_runtime_configure_installs_each_runtime_and_team_dests(monkeypatch, wizard_env, tmp_path):
    codex_dest = tmp_path / "codex-skills"
    claude_dest = tmp_path / "claude-skills"
    installed = []

    def fake_hook(runtime, profile):
        installed.append((runtime, profile))
        return {"runtime": runtime, "action": "installed"}

    monkeypatch.setattr(capture, "install_hooks", fake_hook)
    fetch = Mock(side_effect=lambda api, profile, dest, **kwargs: [{"name": dest.name, "state": "installed"}])
    monkeypatch.setattr(configure.bundles, "fetch", fetch)
    worker = Mock(return_value="started")
    result, _, _ = run_configure(monkeypatch, [
        "http://te.example:52010", "fde_team", "zpk", "tevt_example",
        "codex,claude-code", "auto", "project", "manual", str(codex_dest), str(claude_dest),
        "project", True, True,
    ], start_worker=worker)
    assert result["runtimes"] == ["codex", "claude-code"]
    assert result["runtime"] == "codex"
    assert [runtime for runtime, _ in installed] == ["codex", "claude-code"]
    assert worker.call_count == 1
    assert "codex" in result["team_skills"] and "claude-code" in result["team_skills"]
    cfg = read_json(profile_key("default") / "config.json")
    assert cfg["runtimes"] == ["codex", "claude-code"]
    assert cfg["features"]["team_skills"]["dests"] == {
        "codex": str(codex_dest.resolve()), "claude-code": str(claude_dest.resolve())}
    assert set(capture_policy("default", runtime="codex")) == {str(wizard_env)}
    assert set(capture_policy("default", runtime="claude-code")) == {str(wizard_env)}
    status = cli.status(type("Args", (), {"profile": "default"})())
    assert status["runtimes"] == ["codex", "claude-code"]


def test_manual_capture_clears_auto_scope_and_removes_installed_hooks(monkeypatch, wizard_env, tmp_path):
    hook_file = tmp_path / "hooks.json"
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setattr(configure.capture, "hook_config", Mock(return_value=(hook_file, "te")))
    hook_file.write_text('{"hooks": {}}')
    remove = Mock(return_value={"action": "removed"})
    monkeypatch.setattr(capture, "install_hooks", remove)
    result, _, _ = run_configure(monkeypatch, [
        "https://te.example", "test", "alice", "tevt_example",
        "codex", "manual", "off", "none", True,
    ])
    assert result["features"]["capture"] == {"mode": "manual", "scope": None}
    assert result["features"]["team_skills"] == {"mode": "off", "dest": "", "dests": {}}
    assert capture_policy("default", runtime="codex") == {}
    assert capture_global_policy("default") == {}
    assert runtime_capture_policy("default") == {}
    remove.assert_called_once_with("codex", "default", remove=True)


def test_declining_confirmation_writes_nothing(monkeypatch, wizard_env):
    args = configure.SimpleNamespace(profile="default", project=None, certificate=None, fingerprint=None)
    with pytest.raises(ClientError, match="Nothing applied"):
        configure.configure(args, prompts=FakePrompts([
            "https://te.example", "test", "alice", "tevt_example",
            "codex", "off", "off", "none", False,
        ]))
    assert not (profile_key("default") / "config.json").exists()


def test_missing_interactive_terminal_prints_exact_command(monkeypatch, wizard_env):
    class NotTTY:
        def isatty(self):
            return False

    monkeypatch.setattr(configure.sys, "stdin", NotTTY())
    monkeypatch.setattr(configure, "open", lambda *args, **kwargs: (_ for _ in ()).throw(OSError()), raising=False)
    args = configure.SimpleNamespace(profile="default", project=wizard_env, certificate=None, fingerprint=None)
    with pytest.raises(ClientError, match="configure --project"):
        configure.open_prompts("default", args)
