"""Tenant configuration, membership permissions and machine credentials."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from teamEvolver.admin.console_session import ConsoleSessionManager
from teamEvolver.admin.identity_store import IdentityStore
from teamEvolver.app import create_app
from teamEvolver.config import TeamEvolverConfig
from teamEvolver.runtime.services import RuntimeServices
from teamEvolver.tenants.registry import TenantContext, current_tenant_id

# --------------------------------------------------------------------------- #
# Faithful in-process tenant registry (postgres mode, no live PG)
# --------------------------------------------------------------------------- #


class FakeRegistry:
    """A ``postgres``-mode TenantRegistry stand-in with full CRUD + token map."""

    mode = "postgres"
    default_machine_credential_configured = False

    def __init__(self) -> None:
        self.tenants: dict[str, TenantContext] = {tid: TenantContext(tid, tid) for tid in ("default", "alpha", "beta")}
        self.tokens: dict[str, str] = {}  # agent token -> tenant_id
        self._seq = 0

    # -- lookup -------------------------------------------------------------- #
    def get(self, tid):
        return self.tenants.get(tid)

    def list_tenants(self):
        return list(self.tenants.values())

    def default_context(self):
        return self.tenants["default"]

    def resolve_by_agent_token(self, token):
        tid = self.tokens.get(str(token or ""))
        return self.tenants.get(tid) if tid else None

    # -- admin mutations ----------------------------------------------------- #
    def create_tenant(self, display_name, tenant_id=""):
        if any(t.display_name == display_name for t in self.tenants.values()):
            raise ValueError(f"display_name already in use: {display_name!r}")
        self._seq += 1
        tid = tenant_id or f"t_{self._seq:08d}"
        ctx = TenantContext(tid, display_name)
        self.tenants[tid] = ctx
        token = f"tevt_{tid}_secret"
        self.tokens[token] = tid
        return ctx, token

    def rotate_token(self, tenant_id):
        if tenant_id == "default":
            raise ValueError("default is reserved")
        if tenant_id not in self.tenants:
            return None
        self.tokens = {tok: tid for tok, tid in self.tokens.items() if tid != tenant_id}
        token = f"tevt_{tenant_id}_rotated"
        self.tokens[token] = tenant_id
        return token

    def get_token(self, tenant_id):
        return next((token for token, tid in self.tokens.items() if tid == tenant_id), None)

    def import_token(self, tenant_id, token):
        if self.get_token(tenant_id) != token:
            raise ValueError("key does not match the current tenant key")
        return token

    def set_status(self, tenant_id, status):
        if status not in {"active", "disabled"}:
            raise ValueError(f"invalid tenant status: {status!r}")
        current = self.tenants.get(tenant_id)
        if current is None:
            return False
        self.tenants[tenant_id] = TenantContext(
            current.tenant_id,
            current.display_name,
            status,
            current.config_overrides,
        )
        return True

    def update_tenant_config(self, tenant_id, updates):
        current = self.tenants.get(tenant_id)
        if current is None:
            return None
        config = dict(current.config_overrides)
        for key, value in updates.items():
            if value is None:
                config.pop(key, None)
            else:
                config[key] = value
        self.tenants[tenant_id] = TenantContext(
            current.tenant_id,
            current.display_name,
            current.status,
            config,
        )
        return self.tenants[tenant_id]


# --------------------------------------------------------------------------- #
# api-role services container with the injected registry + console identity
# --------------------------------------------------------------------------- #


class _FakeTx:
    def __init__(self):
        self.pool = SimpleNamespace(schema="test")


def _build_services(config, registry) -> RuntimeServices:
    from teamEvolver.runtime.repository import ResourceLeaseRepository, WorkerTaskRepository
    from teamEvolver.runtime.tasks import build_task_registry

    tx = _FakeTx()
    return RuntimeServices(
        role="api",
        tx=tx,
        tasks=WorkerTaskRepository(tx),
        leases=ResourceLeaseRepository(tx),
        registry=build_task_registry({}, require_complete=False),
        extras={
            "config": config,
            "console_sessions": ConsoleSessionManager(config),
            "tenant_registry": registry,
        },
    )


@pytest.fixture
def config(tmp_path) -> TeamEvolverConfig:
    return TeamEvolverConfig(
        _config_file=str(tmp_path / "config.yaml"),
        skills_runtime_cache_dir=str(tmp_path / "skills"),
        sharing_viking_api_key="",
    )


@pytest.fixture
def registry() -> FakeRegistry:
    return FakeRegistry()


@pytest.fixture
def store(config) -> IdentityStore:
    return IdentityStore(config)


@pytest.fixture
def app(config, registry, monkeypatch):
    monkeypatch.delenv("TEAMEVOLVER_ROOT_API_KEY", raising=False)
    monkeypatch.delenv("TEAMEVOLVER_PLATFORM_ADMINS", raising=False)
    application = create_app(services=_build_services(config, registry))

    # A probe route so RBAC/tenant binding is observable like test_console_rbac.
    @application.get("/api/rbac-probe")
    async def read(request: Request):  # noqa: ANN202
        return {"tenant_id": current_tenant_id(), "user": request.state.console_user}

    return application


@pytest.fixture
def root(app) -> TestClient:
    client = TestClient(app, base_url="http://192.0.2.10:1080")
    resp = client.post("/api/auth/bootstrap", json={"username": "root", "password": "test-password"})
    assert resp.status_code == 200, resp.text
    return client


def _register(app, username: str) -> TestClient:
    client = TestClient(app, base_url="http://192.0.2.10:1080")
    resp = client.post("/api/auth/register", json={"username": username, "password": "test-password"})
    assert resp.status_code == 200, resp.text
    return client


def test_api_docs_require_login_but_no_selected_tenant(app, root):
    paths = ("/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json")
    anonymous = TestClient(app)
    for path in paths:
        assert anonymous.get(path).status_code == 401

    member = _register(app, "reader")
    for path in paths:
        response = member.get(path)
        assert response.status_code == 200, response.text
        if path == "/openapi.json":
            assert "/api/operations/task-logs" in response.json()["paths"]
    denied = member.get("/api/operations/task-logs")
    assert denied.status_code == 403
    assert denied.json()["detail"] == "TENANT_MEMBERSHIP_REQUIRED"


# --------------------------------------------------------------------------- #
# Tenant CRUD / config
# --------------------------------------------------------------------------- #


def test_create_tenant_returns_retained_token(root: TestClient, registry: FakeRegistry):
    resp = root.post("/api/tenants", json={"display_name": "Acme", "account_id": "acme"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["tenant"]["tenant_id"] == "acme"
    assert body["agent_token"].startswith("tevt_")
    # The plaintext token resolves back to its tenant (single Root Key chain).
    assert registry.resolve_by_agent_token(body["agent_token"]).tenant_id == "acme"


def test_view_and_import_existing_token_without_rotation(root, registry):
    created = root.post("/api/tenants", json={"display_name": "Retain", "account_id": "retain"}).json()
    token = created["agent_token"]
    h = {"X-Tenant-Id": "retain"}
    response = root.get("/api/tenants/retain/token", headers=h)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["agent_token"] == token
    assert root.put("/api/tenants/retain/token", headers=h, json={"agent_token": token}).status_code == 200
    assert root.put("/api/tenants/retain/token", headers=h, json={"agent_token": "tevt_wrong"}).status_code == 400
    assert registry.resolve_by_agent_token(token).tenant_id == "retain"
    assert root.get("/api/tenants/alpha/token", headers=h).status_code == 403


def test_only_target_tenant_admin_can_view_or_import_key(app, root, store):
    alice = _register(app, "key-reader")
    store.set_member("alpha", "key-reader", "tenant_admin", "active", "root")
    store.set_member("beta", "key-reader", "member", "active", "root")
    assert alice.get("/api/tenants/alpha/token", headers={"X-Tenant-Id": "alpha"}).status_code == 200
    assert alice.get("/api/tenants/beta/token", headers={"X-Tenant-Id": "beta"}).status_code == 403
    assert alice.put(
        "/api/tenants/beta/token", headers={"X-Tenant-Id": "beta"}, json={"agent_token": "tevt_wrong"},
    ).status_code == 403


@pytest.mark.parametrize("bundled", [True, False], ids=["wheel", "deployment-override"])
def test_tenant_admin_downloads_prefilled_zip_without_changing_portable_client(
    app, root, store, tmp_path, monkeypatch, bundled,
):
    from teamEvolver import agent_skill_package
    from teamEvolver.admin.api.client_credentials import create_router

    # The lightweight tenant fixture does not mount PostgreSQL-only console routes.
    app.include_router(create_router(SimpleNamespace(tx=_FakeTx())))
    package = tmp_path / "teamEvolver"
    package.mkdir()
    monkeypatch.setattr(agent_skill_package, "__file__", str(package / "agent_skill_package.py"))
    monkeypatch.setenv("TEAMEVOLVER_AGENT_HTTPS_URL", "https://te.example:8443")
    monkeypatch.setenv("TEAMEVOLVER_AGENT_CERTIFICATE_SHA256", "a" * 64)
    with ZipFile(package / "te-connect.zip", "w") as archive:
        archive.writestr("te-connect/SKILL.md", "Skill instructions")
        archive.writestr("te-connect/scripts/te.pyz", b"unchanged client bytes")
    client = b"unchanged client bytes"
    if not bundled:
        client = b"independently updated client"
        with ZipFile(tmp_path / "te-connect.zip", "w") as archive:
            archive.writestr("te-connect/SKILL.md", "Newer Skill instructions")
            archive.writestr("te-connect/scripts/te.pyz", client)
    created = root.post("/api/tenants", json={"display_name": "FDE Team", "account_id": "fde"}).json()
    member = _register(app, "fde-member")
    store.set_member("fde", "fde-member", "member", "active", "root")
    url, headers = "/api/tenants/fde/agent-skill-package", {"X-Tenant-Id": "fde"}
    assert member.get(url, headers=headers).status_code == 403
    assert root.get(url, headers={"X-Tenant-Id": "alpha"}).status_code == 403
    response = root.get(url, headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["cache-control"] == "private, no-store"
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.read("te-connect/scripts/te.pyz") == client
        assert json.loads(archive.read("te-connect/scripts/connection.json")) == {
            "url": "https://te.example:8443", "tenant": "fde", "tenant_name": "FDE Team",
            "key": created["agent_token"], "fingerprint": "a" * 64,
        }
    generic = member.get("/api/client-credentials/skill-package", headers=headers)
    assert generic.status_code == 200
    with ZipFile(io.BytesIO(generic.content)) as archive:
        assert archive.read("te-connect/scripts/te.pyz") == client
        assert "te-connect/scripts/connection.json" not in archive.namelist()


def test_create_tenant_requires_platform_admin(app, root: TestClient):
    alice = _register(app, "alice")
    assert alice.post("/api/tenants", json={"display_name": "x"}, headers={"X-Tenant-Id": "alpha"}).status_code == 403


def test_rotate_token_invalidates_the_previous_one(root: TestClient, registry: FakeRegistry):
    created = root.post("/api/tenants", json={"display_name": "Rotate", "account_id": "rot"}).json()
    old = created["agent_token"]
    rotated = root.post("/api/tenants/rot/rotate-token", headers={"X-Tenant-Id": "rot"}).json()
    assert rotated["agent_token"] != old
    assert registry.resolve_by_agent_token(old) is None
    assert registry.resolve_by_agent_token(rotated["agent_token"]).tenant_id == "rot"


def test_set_status_disables_and_rotate_default_is_reserved(root: TestClient):
    root.post("/api/tenants", json={"display_name": "Toggle", "account_id": "tog"})
    assert (
        root.post("/api/tenants/tog/status", json={"status": "disabled"}, headers={"X-Tenant-Id": "tog"}).json()[
            "status"
        ]
        == "disabled"
    )
    assert root.post("/api/tenants/zzz/status", json={"status": "disabled"}).status_code == 404
    # The default tenant's token surface stays reserved.
    assert root.post("/api/tenants/default/rotate-token", headers={"X-Tenant-Id": "default"}).status_code == 400


def test_tenant_config_cas_and_unknown_key_rejected(root: TestClient, registry: FakeRegistry):
    h = {"X-Tenant-Id": "alpha"}
    ok = root.put("/api/tenants/alpha/config", json={"overrides": {"llm_model_id": "test-model"}}, headers=h)
    assert ok.status_code == 200, ok.text
    assert registry.get("alpha").config_overrides["llm_model_id"] == "test-model"
    # Unknown key is refused, never silently ignored.
    assert root.put("/api/tenants/alpha/config", json={"overrides": {"bogus": 1}}, headers=h).status_code == 400
    # A null value deletes the key (merge semantics).
    root.put("/api/tenants/alpha/config", json={"overrides": {"llm_model_id": None}}, headers=h)
    assert "llm_model_id" not in registry.get("alpha").config_overrides
    editable = root.get("/api/tenants/alpha/config", headers=h).json()["editable_keys"]
    for retired in ("max_concurrent_sessions", "max_evolve_per_day"):
        assert retired not in editable
        assert root.put("/api/tenants/alpha/config", json={"overrides": {retired: 1}}, headers=h).status_code == 400


def test_tenant_config_redacts_secrets(root: TestClient, registry: FakeRegistry):
    registry.tenants["alpha"] = TenantContext(
        "alpha",
        "alpha",
        config_overrides={
            "llm_model_id": "model",
            "nested": {"api_token": "secret", "visible": "ok"},
            "connections": [{"password": "secret", "name": "primary"}],
        },
    )
    payload = root.get("/api/tenants/alpha/config", headers={"X-Tenant-Id": "alpha"}).json()
    assert payload["config_overrides"] == {
        "llm_model_id": "model",
        "nested": {"visible": "ok"},
        "connections": [{"name": "primary"}],
    }
    assert payload["secret_presence"]["nested.api_token"] is True
    assert payload["secret_presence"]["connections.0.password"] is True


# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #


def test_registration_has_no_implicit_membership(app, root: TestClient, store: IdentityStore):
    alice = _register(app, "alice")
    assert store.memberships(user_id="alice") == []
    # No selector, and an explicit selector she is not a member of, both 403 on
    # a business path; a control path (users list) stays reachable.
    assert alice.get("/api/rbac-probe").status_code == 403
    assert alice.get("/api/rbac-probe", headers={"X-Tenant-Id": "default"}).status_code == 403
    status = alice.get("/api/auth/status").json()
    assert status["available_tenants"] == []
    assert status["active_tenant_id"] is None
    assert alice.get("/api/users").status_code == 200


def test_roles_are_per_tenant_and_rechecked_every_request(app, root: TestClient, store: IdentityStore):
    alice = _register(app, "alice")
    store.set_member("alpha", "alice", "tenant_admin", "active", "root")
    store.set_member("beta", "alice", "member", "active", "root")
    # tenant_admin on alpha may manage; member on beta may not; no membership on default.
    assert (
        alice.put(
            "/api/tenants/alpha/config", json={"overrides": {"llm_model_id": "test"}}, headers={"X-Tenant-Id": "alpha"}
        ).status_code
        == 200
    )
    assert (
        alice.put(
            "/api/tenants/beta/config", json={"overrides": {"llm_model_id": "test"}}, headers={"X-Tenant-Id": "beta"}
        ).status_code
        == 403
    )
    assert alice.get("/api/rbac-probe", headers={"X-Tenant-Id": "default"}).status_code == 403
    # available_tenants reflects her two active memberships.
    assert alice.get("/api/identity/tenants", headers={"X-Tenant-Id": "alpha"}).json()["tenants"] == [
        {"tenant_id": "alpha", "display_name": "alpha", "status": "active"},
        {"tenant_id": "beta", "display_name": "beta", "status": "active"},
    ]
    assert alice.get("/api/auth/status", headers={"X-Tenant-Id": "alpha"}).json()["active_tenant_id"] == "alpha"
    # Revoking the beta membership is seen on the very next request.
    store.set_member("beta", "alice", "member", "disabled", "root")
    assert alice.get("/api/rbac-probe", headers={"X-Tenant-Id": "beta"}).status_code == 403


def test_platform_admin_governs_any_selected_tenant(root: TestClient):
    assert root.get("/api/rbac-probe", headers={"X-Tenant-Id": "alpha"}).status_code == 200
    assert root.get("/api/tenants/beta/members", headers={"X-Tenant-Id": "beta"}).status_code == 200
    # Platform admin sees every tenant in the list.
    ids = {t["tenant_id"] for t in root.get("/api/tenants").json()["tenants"]}
    assert {"default", "alpha", "beta"} <= ids


def test_tenant_admin_cannot_cross_tenant_or_change_global_identity(app, root: TestClient, store: IdentityStore):
    alice = _register(app, "alice")
    _register(app, "bob")
    store.set_member("alpha", "alice", "tenant_admin", "active", "root")
    h = {"X-Tenant-Id": "alpha"}
    assert (
        alice.put("/api/identity/users/alice/access", json={"platform_role": "platform_admin"}, headers=h).status_code
        == 403
    )
    assert alice.get("/api/openviking-accounts", headers=h).status_code == 403
    # May govern her own tenant's members, but not another tenant's.
    assert alice.put("/api/tenants/alpha/members/bob", json={"role": "member"}, headers=h).status_code == 200
    assert alice.put("/api/tenants/beta/members/bob", json={"role": "tenant_admin"}, headers=h).status_code == 403
    # A platform role can never be assigned through the tenant membership endpoint.
    assert alice.put("/api/tenants/alpha/members/bob", json={"role": "platform_admin"}, headers=h).status_code == 400


def test_disabled_tenant_is_rejected(app, root: TestClient, registry: FakeRegistry, store: IdentityStore):
    alice = _register(app, "alice")
    store.set_member("alpha", "alice", "member", "active", "root")
    registry.set_status("alpha", "disabled")
    assert alice.get("/api/rbac-probe", headers={"X-Tenant-Id": "alpha"}).status_code == 403


def test_last_platform_and_tenant_admin_are_protected(app, root: TestClient, store: IdentityStore):
    _register(app, "alice")
    store.set_member("alpha", "alice", "tenant_admin", "active", "root")
    assert (
        root.put(
            "/api/tenants/alpha/members/alice", json={"status": "disabled"}, headers={"X-Tenant-Id": "alpha"}
        ).status_code
        == 409
    )
    assert root.put("/api/identity/users/root/access", json={"platform_role": "user"}).status_code == 409


# --------------------------------------------------------------------------- #
# Single Root Key chain: tevt_ Agent token resolution + machine-path guard
# --------------------------------------------------------------------------- #


def test_agent_token_resolves_tenant_but_not_console(app, root: TestClient, registry: FakeRegistry):
    created = root.post("/api/tenants", json={"display_name": "Machine", "account_id": "mac"}).json()
    token = created["agent_token"]
    agent = TestClient(app, base_url="http://192.0.2.10:1080")
    headers = {"Authorization": f"Bearer {token}"}
    # A console admin path is refused for a machine credential...
    assert agent.get("/api/users", headers=headers).status_code == 403
    # ...and a machine path binds the token's tenant (probe reports it).
    assert agent.get("/status", headers=headers).status_code in (200, 404)


def test_tenant_key_self_registers_agent_user_without_admin(app, root: TestClient, store: IdentityStore):
    created = root.post("/api/tenants", json={"display_name": "SelfServe", "account_id": "self"}).json()
    tenant_id = created["tenant"]["tenant_id"]
    token = created["agent_token"]
    agent = TestClient(app, base_url="http://192.0.2.10:1080")
    headers = {"Authorization": f"Bearer {token}"}
    response = agent.post("/internal/agents/users/register",
                          json={"user_id": "dev-zpk", "display_name": "ZPK", "password": "self-serve-pass-123",
                                "runtimes": ["codex", "trae"], "project": "team-evolver-oss",
                                "username": "local-user"},
                          headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["registered"] is True and body["created"] is True and body["membership_created"] is True
    assert body["password_set"] is True
    assert body["tenant_id"] == tenant_id
    assert body["runtimes"] == ["codex", "trae"]
    assert {item["runtime"] for item in body["user"]["agent_connections"]} == {"codex", "trae"}
    assert body["user"]["id"] == "dev-zpk" and body["user"]["role"] == "user"
    assert body["user"]["platform_role"] == "user" and body["user"]["password_set"] is True
    login_client = TestClient(app, base_url="http://192.0.2.10:1080")
    login = login_client.post(
        "/api/auth/login", json={"username": "dev-zpk", "password": "self-serve-pass-123"})
    assert login.status_code == 200 and login.json()["user"]["id"] == "dev-zpk"
    users = {item["id"] for item in store.load_registry()["users"]}
    assert "dev-zpk" in users
    memberships = store.memberships(user_id="dev-zpk", tenant_id=tenant_id)
    assert len(memberships) == 1 and memberships[0]["role"] == "member" and memberships[0]["status"] == "active"
    # Idempotent: a new machine registers the same agent user without duplicating membership.
    again = agent.post("/internal/agents/users/register", json={"user_id": "dev-zpk"}, headers=headers)
    assert again.status_code == 200
    assert again.json()["created"] is False and again.json()["membership_created"] is False
    assert len(store.memberships(user_id="dev-zpk", tenant_id=tenant_id)) == 1
    # The tenant Key cannot register a user with an unsupported runtime name.
    ignored = agent.post("/internal/agents/users/register",
                         json={"user_id": "other-dev", "runtimes": ["Bad Runtime!", "claude-code"]}, headers=headers)
    assert ignored.status_code == 200
    assert [item["runtime"] for item in ignored.json()["user"]["agent_connections"]] == ["claude-code"]
    # Console 接入中心 can list connected Agents without exposing credentials.
    listed = root.get("/api/agent-connections", headers={"X-Tenant-Id": tenant_id})
    assert listed.status_code == 200, listed.text
    rows = listed.json()["agents"]
    mine = [row for row in rows if row["user_id"] == "dev-zpk"]
    assert {row["runtime"] for row in mine} == {"codex", "trae"}
    assert all(row["username"] == "local-user" and row["project"] == "team-evolver-oss" for row in mine)
    assert "tevt_" not in listed.text and "self-serve-pass-123" not in listed.text
    # A tenant member sees their own connections, not another member's.
    own = login_client.get("/api/agent-connections", headers={"X-Tenant-Id": tenant_id})
    assert own.status_code == 200
    assert {row["runtime"] for row in own.json()["agents"]} == {"codex", "trae"}
    other = _register(app, "other-member")
    store.set_member(tenant_id, "other-member", "member", "active", "root")
    other_list = other.get("/api/agent-connections", headers={"X-Tenant-Id": tenant_id})
    assert other_list.status_code == 200 and other_list.json()["agents"] == []
    # The tenant Key still cannot reach console admin paths.
    assert agent.get("/api/users", headers=headers).status_code == 403
    assert agent.post("/api/users", json={"id": "evil"}, headers=headers).status_code == 403
    # A disabled membership cannot be silently re-enabled by the tenant Key.
    store.set_member(tenant_id, "dev-zpk", "member", "disabled", "root")
    blocked = agent.post("/internal/agents/users/register", json={"user_id": "dev-zpk"}, headers=headers)
    assert blocked.status_code == 403 and blocked.json()["detail"] == "MEMBERSHIP_DISABLED"
    # An existing account cannot have its console password reset through the tenant Key.
    assert agent.post("/internal/agents/users/register",
                      json={"user_id": "dev-zpk", "password": "attacker-pass-123"},
                      headers=headers).status_code == 403
    # Two machines using the same runtime keep separate connections.
    first = agent.post("/internal/agents/users/register",
                       json={"user_id": "multi-machine", "runtimes": ["codex", "claude-code"],
                             "project": "repo-a", "username": "local-user", "machine": "host-a"},
                       headers=headers)
    assert first.status_code == 200, first.text
    second = agent.post("/internal/agents/users/register",
                        json={"user_id": "multi-machine", "runtimes": ["codex"],
                              "project": "repo-b", "username": "local-user", "machine": "host-b"},
                        headers=headers)
    assert second.status_code == 200, second.text
    expected = {
        ("codex", "host-a", "repo-a"),
        ("claude-code", "host-a", "repo-a"),
        ("codex", "host-b", "repo-b"),
    }
    assert {
        (item["runtime"], item["machine"], item["project"])
        for item in second.json()["user"]["agent_connections"]
    } == expected
    listed_multi = root.get("/api/agent-connections", headers={"X-Tenant-Id": tenant_id})
    rows_multi = [row for row in listed_multi.json()["agents"] if row["user_id"] == "multi-machine"]
    assert {(row["runtime"], row["machine"], row["project"]) for row in rows_multi} == expected
    # Re-registering on the same machine refreshes its rows instead of adding duplicates.
    again = agent.post("/internal/agents/users/register",
                       json={"user_id": "multi-machine", "runtimes": ["codex", "claude-code"],
                             "project": "repo-a2", "username": "local-user", "machine": "host-a"},
                       headers=headers)
    assert again.status_code == 200, again.text
    assert {
        (item["runtime"], item["machine"], item["project"])
        for item in again.json()["user"]["agent_connections"]
    } == {
        ("codex", "host-a", "repo-a2"),
        ("claude-code", "host-a", "repo-a2"),
        ("codex", "host-b", "repo-b"),
    }
    # Password length validation applies when creating a new self-registered user.
    assert agent.post("/internal/agents/users/register",
                      json={"user_id": "short-pass", "password": "123"},
                      headers=headers).status_code == 400
    # Invalid IDs and unsupported characters are rejected.
    assert agent.post("/internal/agents/users/register", json={"user_id": "bad id"}, headers=headers).status_code == 400
    assert agent.post("/internal/agents/users/register", json={"user_id": "alice@example.com"},
                      headers=headers).status_code == 400



def test_team_package_signup_rejects_taken_identity_without_binds(app, root: TestClient, store: IdentityStore):
    from concurrent.futures import ThreadPoolExecutor

    team = root.post("/api/tenants", json={"display_name": "Starter", "account_id": "starter"}).json()
    tenant = team["tenant"]["tenant_id"]
    headers = {"Authorization": f"Bearer {team['agent_token']}"}
    agent = TestClient(app, base_url="http://192.0.2.10:1080")
    path = "/internal/agents/users/signup"
    password = "fixture-password"
    assert agent.post(path, headers=headers, json={"user_id": " "}).json()["detail"] == "USER_ID_REQUIRED"
    for no_password in ({}, {"password": " " * 8}):
        rejected = agent.post(path, headers=headers, json={"user_id": "new-starter", **no_password})
        assert (rejected.status_code, rejected.json()["detail"]) == (400, "PASSWORD_REQUIRED")
    assert not store.memberships(user_id="new-starter", tenant_id=tenant)
    _register(app, "existing-member")
    store.set_member(tenant, "existing-member", "tenant_admin", "active", "root")
    taken = agent.post(path, headers=headers, json={
        "user_id": "Existing-Member", "password": password, "runtimes": ["codex"],
    })
    assert taken.status_code == 409 and taken.json()["detail"] == "USER_ID_TAKEN"
    member = store.memberships(user_id="existing-member", tenant_id=tenant)
    assert len(member) == 1 and member[0]["role"] == "tenant_admin"
    _register(app, "other-account")
    assert agent.post(path, headers=headers, json={"user_id": "other-account", "password": password}).status_code == 409
    assert store.memberships(user_id="other-account", tenant_id=tenant) == []

    def signup(machine):
        return agent.post(path, headers=headers, json={
            "user_id": "new-starter", "password": password, "runtimes": ["trae"], "machine": machine,
        })

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(signup, ("first", "second")))
    assert sorted(response.status_code for response in responses) == [200, 409]
    accepted = next(response.json() for response in responses if response.status_code == 200)
    assert accepted["created"] and accepted["membership_created"] and accepted["password_set"]
    assert len(accepted["user"]["agent_connections"]) == 1
    second_device = agent.post("/internal/agents/users/bind", headers=headers, json={
        "user_id": "new-starter", "password": password, "runtimes": ["trae"], "machine": "other-computer",
    })
    assert second_device.status_code == 200
    result = second_device.json()
    assert not result["created"] and not result["membership_created"]
    assert "other-computer" in {item["machine"] for item in result["user"]["agent_connections"]}
    assert len(result["user"]["agent_connections"]) == 2
    assert len(store.memberships(user_id="new-starter", tenant_id=tenant)) == 1


def test_team_package_binds_existing_account_only_after_password_verification(app, root, store):
    tenant = root.post("/api/tenants", json={"display_name": "ASIS", "account_id": "asis"}).json()
    tid = tenant["tenant"]["tenant_id"]
    agent = TestClient(app, base_url="http://192.0.2.10:1080")
    headers = {"Authorization": f"Bearer {tenant['agent_token']}"}
    path = "/internal/agents/users/bind"
    _register(app, "existing-user")
    before = next(u for u in store.load_registry()["users"] if u["id"] == "existing-user")
    for payload in ({"user_id": "existing-user", "password": "bad"}, {"user_id": "missing", "password": "foo"},
                    {"user_id": "existing-user"}):
        resp = agent.post(path, headers=headers, json=payload)
        assert (resp.status_code, resp.json()["detail"]) == (401, "INVALID_ACCOUNT_CREDENTIALS")
    assert not store.memberships(user_id="existing-user", tenant_id=tid)
    assert all(u["id"] != "missing" for u in store.load_registry()["users"])
    body = {"user_id": "existing-user", "password": "test-password", "runtimes": ["codex"], "machine": "mac"}
    assert agent.post(path, json=body).status_code == 401
    bound = agent.post(path, headers=headers, json=body)
    assert bound.status_code == 200, bound.text
    assert bound.json()["created"] is False and bound.json()["membership_created"] is True
    assert bound.json()["user"]["id"] == "existing-user"
    assert "test-password" not in bound.text
    assert next(u for u in store.load_registry()["users"] if u["id"] == "existing-user")["password_hash"] == \
        before["password_hash"]
    store.set_member(tid, "existing-user", "tenant_admin", "active", "root")
    again = agent.post(path, headers=headers, json=body)
    assert again.status_code == 200 and again.json()["membership_created"] is False
    assert store.memberships(user_id="existing-user", tenant_id=tid)[0]["role"] == "tenant_admin"
    _register(app, "disabled-user")
    store.set_member(tid, "disabled-user", "member", "disabled", "root")
    blocked = agent.post(path, headers=headers, json={**body, "user_id": "disabled-user"})
    assert (blocked.status_code, blocked.json()["detail"]) == (403, "MEMBERSHIP_DISABLED")


def test_agent_token_mismatch_and_invalid_are_rejected(app, root: TestClient):
    created = root.post("/api/tenants", json={"display_name": "Mismatch", "account_id": "mis"}).json()
    token = created["agent_token"]
    agent = TestClient(app, base_url="http://192.0.2.10:1080")
    # A client-supplied selector that disagrees with the token never wins.
    assert agent.get("/status", headers={"Authorization": f"Bearer {token}", "X-Tenant-Id": "beta"}).status_code == 403
    assert agent.get("/status", headers={"Authorization": "Bearer tevt_nope"}).status_code == 401
