import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from teamEvolver.client import __main__ as cli
from teamEvolver.client import capture
from teamEvolver.client.local import ClientError, atomic_json, capture_policy, profile_key, read_json


def setup_args(project=None):
    args = ["setup", "--url", "https://te.example", "--tenant", "test"]
    if project is not None:
        args += ["--project", str(project)]
    return cli.build_parser().parse_args(args)


@pytest.fixture
def setup_state(monkeypatch, tmp_path):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli, "require_ready", Mock())
    project = tmp_path / "project"
    project.mkdir()
    cfg = {"url": "https://te.example", "tenant": "test", "user_id": "tester"}
    base = profile_key("default")
    atomic_json(base / "config.json", cfg)
    atomic_json(base / "credential.json", {"token": "tevt_current"})
    return project


def test_setup_uses_existing_tenant_key_and_does_not_enable_capture_without_project(setup_state, monkeypatch):
    verify = Mock()
    monkeypatch.setattr(cli, "verify_client", verify)
    monkeypatch.setattr(cli, "save_tenant_connection", Mock(side_effect=AssertionError("login must not repeat")))
    monkeypatch.setattr(capture, "install_hooks", Mock(side_effect=AssertionError("no hook should be installed")))
    monkeypatch.setattr(cli, "start_capture_worker", Mock(side_effect=AssertionError("no worker should start")))
    result = cli.setup(setup_args())
    assert result["connected"] and not result["capture_configured_by_setup"]
    assert verify.called and capture_policy("default") == {}


def test_setup_only_opts_in_the_requested_project_after_confirmation(setup_state, monkeypatch):
    project = setup_state
    verify = Mock()
    save_key = Mock(side_effect=AssertionError("login must not repeat"))
    hook = Mock(return_value={"runtime": "codex"})
    worker = Mock(return_value="started")
    confirm = Mock(side_effect=ClientError("declined"))
    monkeypatch.setattr(cli, "verify_client", verify)
    monkeypatch.setattr(cli, "save_tenant_connection", save_key)
    monkeypatch.setattr(capture, "hook_config", Mock())
    monkeypatch.setattr(capture, "install_hooks", hook)
    monkeypatch.setattr(cli, "start_capture_worker", worker)
    monkeypatch.setattr(cli, "acknowledge", confirm)
    with pytest.raises(ClientError, match="declined"):
        cli.setup(setup_args(project))
    hook.assert_not_called()
    worker.assert_not_called()
    verify.assert_not_called()
    save_key.assert_not_called()
    assert capture_policy("default") == {}

    confirm.side_effect = None
    result = cli.setup(setup_args(project))
    assert result["worker"] == "started"
    assert set(capture_policy("default")) == {str(project)}
    assert str(project) in confirm.call_args.args[0]
    hook.assert_called_once_with("codex", "default")
    worker.assert_called_once_with("default")


def test_setup_without_terminal_or_stdin_does_not_make_network_calls(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    network = Mock()
    monkeypatch.setattr(cli, "save_tenant_connection", network)
    with pytest.raises(ClientError, match="interactive terminal"):
        cli.setup(setup_args(Path(".")))
    network.assert_not_called()


def test_setup_checks_user_certificate_and_health_before_saving_key(monkeypatch, tmp_path):
    from teamEvolver.client import onboarding

    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(onboarding, "public_certificate", Mock(return_value="public-test-certificate"))
    seen = []
    monkeypatch.setattr(cli, "require_ready", lambda *args: seen.append(("health", *args)))

    def save_key(a, prior, url, tenant, cert):
        seen.append(("save-key", url, tenant, cert))
        return {"url": url, "tenant": tenant, "user_id": "test", "certificate_pem": cert}

    monkeypatch.setattr(cli, "save_tenant_connection", save_key)
    monkeypatch.setattr(cli, "verify_client", Mock())
    args = cli.build_parser().parse_args([
        "setup", "--url", "https://te.example:52443", "--tenant", "test", "--certificate", str(tmp_path / "te.pem"),
    ])
    assert cli.setup(args)["connected"]
    assert [entry[0] for entry in seen] == ["health", "save-key"]
    assert seen[-1] == ("save-key", "https://te.example:52443", "test", "public-test-certificate")
    assert capture_policy("default") == {}


def test_onboard_asks_only_for_missing_settings_and_does_not_probe(monkeypatch, tmp_path):
    from teamEvolver.client import onboarding

    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    probe, verify = Mock(), Mock()
    monkeypatch.setattr(onboarding, "require_ready", probe)
    args = cli.build_parser().parse_args(["onboard", "--tenant", "test"])
    result = onboarding.onboarding_plan(args, verify=verify)
    assert result["state"] == "needs_target" and result["missing"] == ["url"]
    assert "setup_command" not in result
    probe.assert_not_called()
    verify.assert_not_called()


def test_onboard_probes_standard_https_without_certificate_or_password(monkeypatch, tmp_path):
    import shlex

    from teamEvolver.client import onboarding

    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    probe, verify = Mock(), Mock()
    monkeypatch.setattr(onboarding, "require_ready", probe)
    args = cli.build_parser().parse_args(["onboard", "--url", "https://te.example", "--tenant", "test"])
    result = onboarding.onboarding_plan(args, verify=verify)
    probe.assert_called_once_with("https://te.example", "test", None)
    verify.assert_not_called()
    assert result["state"] == "needs_setup" and result["endpoint_ready"]
    assert shlex.split(result["setup_command"])[-5:] == ["setup", "--url", "https://te.example", "--tenant", "test"]
    assert not (tmp_path / "state").exists()


def test_onboard_reports_network_issue_without_attempting_login(monkeypatch, tmp_path):
    from teamEvolver.client import onboarding
    from teamEvolver.client.http import ProbeError

    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(onboarding, "require_ready", Mock(side_effect=ProbeError("TE_UNREACHABLE", "not reachable")))
    verify = Mock()
    args = cli.build_parser().parse_args(["onboard", "--url", "https://te.example", "--tenant", "test"])
    plan = onboarding.onboarding_plan(args, verify=verify)
    assert plan["state"] == "target_unreachable" and plan["connection_issue"] == "not reachable"
    assert plan["issue_code"] == "TE_UNREACHABLE" and "setup_command" not in plan
    assert not (tmp_path / "state").exists()
    verify.assert_not_called()


@pytest.mark.parametrize(("url", "code"), [
    ("http://[bad", "INVALID_URL"),
    ("http://127.0.0.1:bad", "INVALID_URL"),
    ("https://te.example?", "INVALID_URL"),
    ("https://te.example#", "INVALID_URL"),
])
def test_onboard_invalid_address_never_probes(url, code, monkeypatch, tmp_path):
    from teamEvolver.client import onboarding

    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    probe, verify = Mock(), Mock()
    monkeypatch.setattr(onboarding, "require_ready", probe)
    args = cli.build_parser().parse_args(["onboard", "--url", url, "--tenant", "test"])
    plan = onboarding.onboarding_plan(args, verify=verify)
    assert plan["state"] == "invalid_target" and plan["issue_code"] == code
    assert "setup_command" not in plan
    probe.assert_not_called()
    verify.assert_not_called()


@pytest.mark.parametrize("answer", ["", "yes"])
def test_setup_first_use_checks_https_and_requires_human_before_saving_key(answer, monkeypatch, tmp_path):
    from teamEvolver.client import discovery, onboarding
    from teamEvolver.client.http import ProbeError

    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    order = []
    url = "https://10.0.0.1:8443"

    def hint(_, *, policy):
        policy["trust_on_first_use"] = True
        return url, True

    def require_ready(target, tenant, cert):
        assert (target, tenant) == (url, "pilot")
        if cert is None:
            raise ProbeError("TLS_CERTIFICATE", "private TLS")
        assert cert == "presented-cert"
        order.append("tls")

    def confirm(prompt):
        assert "Trust this server" in prompt
        assert order == ["tls"]
        order.append("confirm")
        return answer

    def save_key(a, previous, target, tenant, cert):
        assert order == ["tls", "confirm"] and cert == "presented-cert"
        order.append("save-key")
        return {"url": target, "tenant": tenant, "user_id": "user"}

    monkeypatch.setattr(onboarding.discovery, "discovery_https", hint)
    monkeypatch.setattr(discovery, "peer_certificate", lambda _: ("a" * 64, "presented-cert"))
    monkeypatch.setattr(cli, "require_ready", require_ready)
    monkeypatch.setattr("builtins.input", confirm)
    monkeypatch.setattr(cli, "save_tenant_connection", save_key)
    monkeypatch.setattr(cli, "verify_client", Mock())
    args = cli.build_parser().parse_args(["setup", "--url", "http://10.0.0.1:52010", "--tenant", "pilot"])
    if answer:
        assert cli.setup(args)["connected"]
        assert order[-1] == "save-key"
    else:
        with pytest.raises(ClientError, match="No trust was saved"):
            cli.setup(args)
        assert order == ["tls", "confirm"] and not (tmp_path / "state").exists()


def test_capture_enable_runs_without_prompt_and_scopes_the_selected_runtime(setup_state, monkeypatch, capsys):
    project = setup_state
    codex_home = project.parent / "codex"
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr("builtins.input", Mock(side_effect=AssertionError("capture enable must not prompt")))
    verify = Mock()
    monkeypatch.setattr(cli, "verify_client", verify)
    worker = Mock(side_effect=["started", "already-running"])
    monkeypatch.setattr(cli, "start_capture_worker", worker)
    args = ["capture", "enable", "--runtime", "codex", "--tenant", "test", "--project", str(project)]
    assert cli.main(args) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["worker"] == "started" and first["tenant"] == "test" and first["project"] == str(project)
    assert set(read_json(codex_home / "hooks.json")["hooks"]) == {"Stop"}
    assert capture_policy("default", runtime="codex") == {str(project): first["authorized_since"]}
    assert not capture_policy("default", runtime="claude-code")
    assert not capture_policy("default", runtime="deepseek-harness")
    assert cli.main(args) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["worker"] == "already-running" and second["authorized_since"] == first["authorized_since"]
    assert len(read_json(codex_home / "hooks.json")["hooks"]["Stop"]) == 1
    assert verify.call_count == 2
    assert worker.call_args.kwargs == {"require_runtime_scope": True}
    assert cli.main(["capture", "deny", str(project)]) == 0
    assert json.loads(capsys.readouterr().out)["runtime_projects"] == {}
    assert capture_policy("default", runtime="codex") == {}


@pytest.mark.parametrize("failure", ["tenant", "relative", "root", "verify", "worker"])
def test_capture_enable_fails_without_new_scope_on_invalid_input_or_startup_failure(
    setup_state, monkeypatch, failure,
):
    project = setup_state
    verify = Mock(side_effect=ClientError("unverified")) if failure == "verify" else Mock()
    hook = Mock()
    worker = Mock(side_effect=ClientError("could not start")) if failure == "worker" else Mock()
    monkeypatch.setattr(cli, "verify_client", verify)
    monkeypatch.setattr(capture, "install_hooks", hook)
    monkeypatch.setattr(cli, "start_capture_worker", worker)
    path = "." if failure == "relative" else project.anchor if failure == "root" else str(project)
    args = ["capture", "enable", "--runtime", "codex", "--tenant", "other" if failure == "tenant" else "test",
            "--project", path]
    assert cli.main(args) == 1
    assert not capture_policy("default", runtime="codex")
    if failure not in {"verify", "worker"}:
        verify.assert_not_called()
    if failure != "worker":
        hook.assert_not_called()
        worker.assert_not_called()



def test_capture_enable_does_not_reuse_worker_from_older_zip(setup_state, monkeypatch):
    monkeypatch.setattr(cli.time, "sleep", Mock())
    spawn = Mock()
    monkeypatch.setattr(cli.subprocess, "Popen", spawn)
    base = profile_key("default")
    with capture.exclusive(base / "worker.lock"):
        assert cli.start_capture_worker("default") == "already-running"
        with pytest.raises(ClientError, match="older TE capture worker"):
            cli.start_capture_worker("default", require_runtime_scope=True)
        with capture.exclusive(base / "worker-runtime-scope.lock"):
            assert cli.start_capture_worker("default", require_runtime_scope=True) == "already-running"
    spawn.assert_not_called()
