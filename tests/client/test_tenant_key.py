from io import StringIO
from unittest.mock import Mock

import pytest

from teamEvolver.client import __main__ as cli
from teamEvolver.client import capture, onboarding
from teamEvolver.client.http import ApiError
from teamEvolver.client.local import ClientError, atomic_json, capture_policy, config, profile_key, read_json


@pytest.fixture
def key_setup(monkeypatch, tmp_path):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "profile"))
    current = "tevt_current-key"
    monkeypatch.setattr(cli.sys, "stdin", StringIO(current + "\n"))
    monkeypatch.setattr(onboarding.getpass, "getuser", lambda: "current.user")
    api = Mock()
    api.request.return_value = (200, {}, {"subject": {"tenant_id": "pilot", "user_id": "current.user"}})
    factory = Mock(return_value=api)
    monkeypatch.setattr(cli, "API", factory)
    readiness = Mock()
    monkeypatch.setattr(cli, "require_ready", readiness)
    args = cli.build_parser().parse_args([
        "setup", "--url", "https://te.example:8443", "--tenant", "pilot", "--key-stdin",
    ])
    return args, current, api, factory, readiness


def test_tenant_key_is_verified_as_is_and_saved_without_expiry(key_setup, monkeypatch):
    args, key, api, factory, readiness = key_setup
    hook = Mock()
    monkeypatch.setattr(capture, "install_hooks", hook)
    result = cli.setup(args)
    readiness.assert_called_once_with("https://te.example:8443", "pilot", None)
    factory.assert_called_once_with("https://te.example:8443", "pilot", token=key, certificate=None)
    api.request.assert_called_once_with("GET", "/internal/agents/context/describe", query={"user_id": "current.user"})
    assert result["connected"] and key not in str(result)
    assert "expires_at" not in config("default")
    assert read_json(profile_key("default") / "credential.json") == {"token": key}
    assert not capture_policy("default")
    hook.assert_not_called()
    report = cli.doctor(args, config("default"))
    assert report["credential_type"] == "tenant_key" and report["expires_at"] is None and key not in str(report)


def test_legacy_connection_migrates_without_changing_agent_identity(key_setup):
    args, key, api, _, _ = key_setup
    base = profile_key("default")
    atomic_json(base / "credential.json", {"id": "legacy", "token": "tevc_legacy"})
    atomic_json(base / "config.json", {"url": args.url, "tenant": args.tenant, "user_id": "previous-user",
                                       "expires_at": "2027-01-01", "tool_content": "omit"})
    api.request.return_value = (200, {}, {"subject": {"tenant_id": args.tenant, "user_id": "previous-user"}})
    assert cli.setup(args)["user_id"] == "previous-user"
    assert "expires_at" not in config("default")
    assert read_json(base / "credential.json") == {"token": key}


@pytest.mark.parametrize("error", [ApiError(401, None), None])
def test_failed_verification_does_not_store_key(key_setup, error):
    args, _, api, _, _ = key_setup
    api.request.side_effect = error
    api.request.return_value = (200, {}, {"subject": {"tenant_id": "other", "user_id": "current.user"}})
    with pytest.raises(ClientError):
        cli.setup(args)
    assert not profile_key("default").exists()


def test_no_plaintext_key_or_prompt_on_unconfirmed_https(key_setup, monkeypatch):
    args, _, _, factory, readiness = key_setup
    from teamEvolver.client.http import ProbeError

    def discover(_, *, policy):
        policy["trust_on_first_use"] = True
        return "https://10.0.0.1:8443", True

    monkeypatch.setattr(onboarding.discovery, "discovery_https", discover)
    args.url = "http://10.0.0.1:52010"
    readiness.side_effect = ProbeError("TLS_CERTIFICATE", "private cert")
    with pytest.raises(ClientError, match="confirmation requires a terminal"):
        cli.setup(args)
    factory.assert_not_called()
    assert not profile_key("default").exists()
