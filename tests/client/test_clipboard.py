import json
from unittest.mock import Mock

import pytest

from teamEvolver.client import __main__ as cli
from teamEvolver.client import clipboard, discovery, onboarding
from teamEvolver.client.http import ProbeError
from teamEvolver.client.local import ClientError, config, profile_key, read_json


def copied(**changes):
    return clipboard.MARKER + json.dumps({
        "url": "https://te.example:8443/", "tenant": "pilot", "key": "tevt_example", "fingerprint": "a" * 64,
        **changes,
    })


@pytest.mark.parametrize("text", [
    "unrelated secret tevt_other", copied(other="data"),
    copied(url="https://te.example/path?token=secret"), copied(key="not-a-tenant-key"),
    copied(fingerprint="not-a-fingerprint"), clipboard.MARKER + "[[][]",
])
def test_clipboard_payload_is_strict_and_errors_do_not_echo_contents(text):
    with pytest.raises(ClientError) as error:
        clipboard.parse(text)
    assert text not in str(error.value)
    assert "tevt_" not in str(error.value)


def test_clipboard_payload_accepts_internal_http_url():
    data = clipboard.MARKER + json.dumps({
        "url": "http://10.0.0.1:52010", "tenant": "pilot", "key": "tevt_example",
    })
    assert clipboard.parse(data) == {
        "url": "http://10.0.0.1:52010", "tenant": "pilot", "key": "tevt_example",
    }


def test_clipboard_command_on_mac_does_not_pass_data_as_argument(monkeypatch):
    monkeypatch.setattr(clipboard.sys, "platform", "darwin")
    assert clipboard.clipboard_command() == ["/usr/bin/pbpaste", "-Prefer", "txt"]


def test_clipboard_setup_verifies_https_pin_and_saves_only_after_auth(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(onboarding.getpass, "getuser", lambda: "test.user")
    read, pin, ready = Mock(return_value=copied()), Mock(return_value="pem"), Mock()
    monkeypatch.setattr(clipboard, "read_clipboard", read)
    monkeypatch.setattr(discovery, "pinned_certificate", pin)
    monkeypatch.setattr(cli, "require_ready", ready)
    api = Mock()
    api.request.return_value = (200, {}, {"subject": {"tenant_id": "pilot", "user_id": "test.user"}})
    factory = Mock(return_value=api)
    monkeypatch.setattr(cli, "API", factory)
    assert cli.main(["setup", "--clipboard"]) == 0
    out = capsys.readouterr()
    assert "tevt_example" not in out.out + out.err
    assert json.loads(out.out)["connected"]
    read.assert_called_once_with()
    pin.assert_called_once_with("https://te.example:8443", "a" * 64)
    ready.assert_called_once_with("https://te.example:8443", "pilot", "pem")
    factory.assert_called_once_with("https://te.example:8443", "pilot", token="tevt_example", certificate="pem")
    assert read_json(profile_key("default") / "credential.json")["token"] == "tevt_example"
    assert config("default")["certificate_pem"] == "pem"
    assert not (profile_key("default") / "capture.json").exists()


@pytest.mark.parametrize(("extra", "error"), [
    (["--tenant", "other"], "does not match"),
    (["--url", "https://other.example"], "does not match"),
    (["--fingerprint", "b" * 64], "conflicts"),
    (["--project", "."], "requires confirmation"),
])
def test_clipboard_setup_stops_on_mismatch_or_unapproved_capture(monkeypatch, tmp_path, extra, error):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(clipboard, "read_clipboard", Mock(return_value=copied()))
    api = Mock()
    monkeypatch.setattr(cli, "API", api)
    args = cli.build_parser().parse_args(["setup", "--clipboard", *extra])
    with pytest.raises(ClientError, match=error):
        cli.setup(args)
    api.assert_not_called()
    assert not profile_key("default").exists()


def test_clipboard_wrong_peer_pin_never_sends_key(monkeypatch, tmp_path):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(clipboard, "read_clipboard", Mock(return_value=copied()))
    monkeypatch.setattr(discovery, "peer_certificate", Mock(return_value=("b" * 64, "pem")))
    api = Mock()
    monkeypatch.setattr(cli, "API", api)
    with pytest.raises(ProbeError, match="does not match"):
        cli.setup(cli.build_parser().parse_args(["setup", "--clipboard"]))
    api.assert_not_called()
    assert not profile_key("default").exists()
