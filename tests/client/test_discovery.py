import json
from io import BytesIO
from unittest.mock import Mock
from urllib.error import HTTPError

import pytest

from teamEvolver.client import __main__ as cli
from teamEvolver.client import discovery, onboarding
from teamEvolver.client.http import ProbeError


def test_discovery_fetches_one_public_hint_without_credentials(monkeypatch):
    payload = {"protocol": discovery.DISCOVERY_PROTOCOL, "https_url": "https://te.example:8443/base"}
    opener = Mock()
    opener.open.return_value = BytesIO(json.dumps(payload).encode())
    monkeypatch.setattr(discovery, "build_opener", Mock(return_value=opener))
    assert discovery.discovery_https("http://te.example:52010/base") == (payload["https_url"], True)
    request = opener.open.call_args.args[0]
    assert request.full_url == "http://te.example:52010/base/api/agent-connect"
    assert request.header_items() == [("Accept", "application/json")]
    assert request.data is None and request.get_method() == "GET"


def test_discovery_returns_supplied_http_target_when_te_advertises_no_https(monkeypatch):
    opener = Mock()
    payload = {"protocol": discovery.DISCOVERY_PROTOCOL, "https_url": None}
    opener.open.return_value = BytesIO(json.dumps(payload).encode())
    monkeypatch.setattr(discovery, "build_opener", Mock(return_value=opener))
    assert discovery.discovery_https("http://10.0.0.1:52010/base") == ("http://10.0.0.1:52010/base", False)


def test_discovery_rejects_untrusted_cross_host_hint(monkeypatch):
    opener = Mock()
    data = {"protocol": discovery.DISCOVERY_PROTOCOL, "https_url": "https://different.example"}
    opener.open.return_value = BytesIO(json.dumps(data).encode())
    monkeypatch.setattr(discovery, "build_opener", Mock(return_value=opener))
    with pytest.raises(ProbeError) as error:
        discovery.discovery_https("http://te.example:52010")
    assert error.value.code == "CONFIRM_HTTPS_HOST"


def test_same_host_redirect_is_only_an_https_hint(monkeypatch):
    opener = Mock()
    opener.open.side_effect = HTTPError("http://te.example/api/agent-connect", 308, "Permanent Redirect",
                                       {"Location": "https://te.example:8543/prefix/api/agent-connect"}, BytesIO())
    monkeypatch.setattr(discovery, "build_opener", Mock(return_value=opener))
    assert discovery.discovery_https("http://te.example") == ("https://te.example:8543/prefix", True)
    assert opener.open.call_count == 1


def test_onboard_remote_http_with_no_tls_gives_operator_action(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "profile"))
    monkeypatch.setattr(discovery, "discovery_https", lambda _, **kw: ("https://te.example", False))
    monkeypatch.setattr(onboarding, "require_ready", Mock(side_effect=ProbeError("TE_UNREACHABLE", "unreachable")))
    args = cli.build_parser().parse_args(["onboard", "--url", "http://te.example:52010", "--tenant", "pilot"])
    verify = Mock()
    result = onboarding.onboarding_plan(args, verify=verify)
    assert result["issue_code"] == "TE_HTTPS_NOT_CONFIGURED"
    assert "setup_command" not in result
    verify.assert_not_called()


def test_onboard_http_only_endpoint_uses_supplied_http_url(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "profile"))
    monkeypatch.setattr(discovery, "discovery_https",
                        lambda origin, *, policy: ("http://te.example:52010", False))
    monkeypatch.setattr(onboarding, "require_ready", Mock())
    verify = Mock()
    args = cli.build_parser().parse_args(["onboard", "--url", "http://te.example:52010", "--tenant", "pilot"])
    result = onboarding.onboarding_plan(args, verify=verify)
    assert result["state"] == "needs_setup"
    assert result["url"] == "http://te.example:52010"
    assert "--url http://te.example:52010" in result["setup_command"]
    verify.assert_not_called()


def test_private_https_requires_supplied_fingerprint_then_verifies_tls(monkeypatch, tmp_path):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "profile"))
    https = "https://te.example:8443"
    monkeypatch.setattr(discovery, "discovery_https", lambda _, **kw: (https, True))
    monkeypatch.setattr(discovery, "peer_certificate", Mock(return_value=("a" * 64, "presented-peM")))
    ready = Mock(side_effect=ProbeError("TLS_CERTIFICATE", "private cert"))
    monkeypatch.setattr(onboarding, "require_ready", ready)
    verify = Mock()
    args = cli.build_parser().parse_args(["onboard", "--url", "http://te.example:52010", "--tenant", "pilot"])
    result = onboarding.onboarding_plan(args, verify=verify)
    assert result["state"] == "needs_fingerprint" and "setup_command" not in result
    discovery.peer_certificate.assert_not_called()
    args.fingerprint = "b" * 64
    assert onboarding.onboarding_plan(args, verify=verify)["issue_code"] == "TE_FINGERPRINT_MISMATCH"
    args.fingerprint = "AA:" * 31 + "AA"
    ready.side_effect = None
    result = onboarding.onboarding_plan(args, verify=verify)
    assert result["state"] == "needs_setup"
    assert "--fingerprint " + "a" * 64 in result["setup_command"]
    assert https in result["setup_command"] and "http://te.example" not in result["setup_command"]
    ready.assert_called_with(https, "pilot", "presented-peM")
    verify.assert_not_called()


def test_onboard_offers_one_command_on_advertised_private_ip_without_trusting_it(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "profile"))

    def hint(_, *, policy):
        policy["trust_on_first_use"] = True
        return "https://10.0.0.1:8443", True

    monkeypatch.setattr(discovery, "discovery_https", hint)
    monkeypatch.setattr(onboarding, "require_ready", Mock(side_effect=ProbeError("TLS_CERTIFICATE", "untrusted")))
    peer = Mock()
    monkeypatch.setattr(discovery, "peer_certificate", peer)
    args = cli.build_parser().parse_args(["onboard", "--url", "http://10.0.0.1:52010", "--tenant", "pilot"])
    plan = onboarding.onboarding_plan(args, verify=Mock())
    assert plan["state"] == "needs_setup" and plan["first_use_confirmation"]
    assert "--url http://10.0.0.1:52010" in plan["setup_command"] and "--fingerprint" not in plan["setup_command"]
    assert "endpoint_ready" not in plan
    peer.assert_not_called()
    assert not (tmp_path / "profile").exists()


def test_target_for_allows_guided_reconfigure_to_update_profile_url_and_user_id(monkeypatch):
    from types import SimpleNamespace

    from teamEvolver.client import onboarding as ob

    monkeypatch.setattr(ob, "require_ready", Mock())
    previous = {
        "url": "https://te.example:52443", "tenant": "pilot", "user_id": "old-user",
        "certificate_pem": "old-pem",
    }
    target = SimpleNamespace(
        url="http://te.example:52010/", tenant="pilot", user_id="new-user",
        certificate=None, fingerprint=None,
    )
    with pytest.raises(ob.TargetError) as error:
        ob.target_for(target, previous)
    assert error.value.code == "PROFILE_CONFLICT"
    url, tenant, certificate, _ = ob.target_for(target, previous, allow_profile_change=True)
    assert (url, tenant, certificate) == ("http://te.example:52010", "pilot", None)


def test_public_address_or_missing_policy_disables_first_use():
    assert not discovery.eligible_for_first_use("https://203.0.113.4", {"trust_on_first_use": True})
    assert not discovery.eligible_for_first_use("https://10.0.0.1", {})
    assert not discovery.eligible_for_first_use("https://10.0.0.1", {"trust_on_first_use": False})
    assert discovery.eligible_for_first_use("https://10.0.0.1", {"trust_on_first_use": True})
