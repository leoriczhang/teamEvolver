from fastapi.testclient import TestClient

from teamEvolver.app import create_app

PROFILE_DISCOVERY = {"version": 1, "routing": "project-first", "credential_scope": "instance-tenant"}


def test_api_advertises_only_configured_https(monkeypatch):
    monkeypatch.delenv("TEAMEVOLVER_AGENT_TRUST_ON_FIRST_USE", raising=False)
    monkeypatch.setenv("TEAMEVOLVER_AGENT_HTTPS_URL", "https://te.example:8443/")
    response = TestClient(create_app()).get("/api/agent-connect", headers={"Host": "untrusted.example"})
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    assert response.json() == {"protocol": "teamevolver.agent-connect.v1", "https_url": "https://te.example:8443",
                               "client_connections": PROFILE_DISCOVERY}
    monkeypatch.delenv("TEAMEVOLVER_AGENT_HTTPS_URL")
    assert TestClient(create_app()).get("/api/agent-connect").json()["https_url"] is None


def test_first_use_hint_is_opt_in_and_contains_no_certificate(monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_AGENT_TRUST_ON_FIRST_USE", "1")
    monkeypatch.setenv("TEAMEVOLVER_AGENT_HTTPS_URL", "https://10.0.0.1:8443")
    assert TestClient(create_app()).get("/api/agent-connect").json() == {
        "protocol": "teamevolver.agent-connect.v1", "https_url": "https://10.0.0.1:8443", "trust_on_first_use": True,
        "client_connections": PROFILE_DISCOVERY,
    }
    monkeypatch.delenv("TEAMEVOLVER_AGENT_HTTPS_URL")
    assert "trust_on_first_use" not in TestClient(create_app()).get("/api/agent-connect").json()


def test_pinned_certificate_is_only_copied_from_the_configured_https_origin(monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_AGENT_HTTPS_URL", "https://te.example:8443")
    monkeypatch.setenv("TEAMEVOLVER_AGENT_CERTIFICATE_SHA256", "ab:" * 31 + "ab")
    client = TestClient(create_app())
    assert "certificate_sha256" not in client.get("http://te.example:8443/api/agent-connect").json()
    assert "certificate_sha256" not in client.get("https://other.example:8443/api/agent-connect").json()
    assert client.get("https://te.example:8443/api/agent-connect").json()["certificate_sha256"] == "ab" * 32
