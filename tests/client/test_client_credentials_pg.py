"""Exercise the real credential/RLS and request path without a model or external credentials."""

import hashlib
import json
import secrets
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from session_ingestion.handlers import SessionIngestionDeps, register_handlers
from session_ingestion.payloads import SessionPayloads
from teamEvolver.app import create_app
from teamEvolver.config import TeamEvolverConfig
from teamEvolver.config_runtime import TENANT_CONFIG_MODULES, ConfigRepository
from teamEvolver.database import SchemaRunner
from teamEvolver.database.pool import DatabasePool
from teamEvolver.database.transaction import TransactionManager
from teamEvolver.runtime.services import build_services
from teamEvolver.runtime.worker import process_once
from tests.support.app import _Registry
from tests.support.ingestion import _StageRunner


class Identity:
    def resolve(self, token):
        return {"id": "alice", "platform_role": "user"} if token == "test-console-session" else None


@pytest.mark.postgres
def test_one_machine_routes_to_two_isolated_te_instances(pg_env, tmp_path, monkeypatch):
    from teamEvolver.client import reporting, ui
    from teamEvolver.client.local import ClientError, config, set_runtime_capture_scope

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    monkeypatch.setenv("TRAE_CHAT_SESSION_ID", "two-te-instances")
    monkeypatch.setattr(ui, "require_ready", lambda *args: None)
    project = tmp_path / "project"
    project.mkdir()
    other_project = tmp_path / "other"
    other_project.mkdir()

    schema = pg_env.schema + "_other"
    pool = DatabasePool(dsn=pg_env.tx.pool._dsn, schema=schema, ssl="disable")
    other = TransactionManager(pool)
    origin_a, origin_b = "http://te-one.example:52010", "http://te-two.example:52010"

    async def prepare():
        async with pool.admin_conn() as conn:
            await conn.execute(f"CREATE SCHEMA {schema}")
            await SchemaRunner(schema=schema).apply(conn)
            await conn.execute(f"INSERT INTO {schema}.tenants(tenant_id,display_name) VALUES ('alpha','Alpha')")
        async with other.tenant_tx("alpha") as conn:
            await ConfigRepository(other).create_tenant_defaults(
                conn, tenant_id="alpha", defaults={name: {} for name in TENANT_CONFIG_MODULES})

    def instance(tx):
        async def seed(conn):
            await conn.execute(f"INSERT INTO {tx.pool.schema}.console_users VALUES "
                               """('alice','{"id":"alice","status":"active","platform_role":"user"}')""")
            await conn.execute(f"INSERT INTO {tx.pool.schema}.tenant_memberships VALUES ($1,$2,$3)",
                               "alpha", "alice", json.dumps(
                                   {"tenant_id": "alpha", "user_id": "alice", "status": "active", "role": "member"}))
        tx.run_admin_tx(seed)
        cfg = TeamEvolverConfig(storage_pg_enabled=True, storage_pg_dsn=tx.pool._dsn,
                                storage_pg_schema=tx.pool.schema)
        registry = _Registry()
        extras = {"config": cfg, "config_repo": ConfigRepository(tx), "console_sessions": Identity(),
                  "tenant_registry": registry, "session_payloads": SessionPayloads(tx)}
        browser = TestClient(create_app(services=build_services(role="api", tx=tx, extras=extras)))
        browser.cookies.set("teamEvolver_console_session", "test-console-session")
        key = "tevc_" + secrets.token_urlsafe(32)
        generated = browser.post("/api/client-credentials", headers={"X-Tenant-Id": "alpha"},
                                 json={"label": "test", "token_hash": hashlib.sha256(key.encode()).hexdigest()})
        assert generated.status_code == 201, generated.text
        return browser, key

    try:
        pool.run(prepare())
        instances = {origin_a: instance(pg_env.tx), origin_b: instance(other)}

        class LocalAPI:
            def __init__(self, url, tenant, *, token, certificate=None):
                self.browser = TestClient(instances[url.rstrip("/")][0].app)
                self.headers = {"X-Tenant-Id": tenant, "Authorization": f"Bearer {token}"}

            def request(self, method, path, *, query=None, body=None):
                r = self.browser.request(method, path, headers=self.headers, params=query, json=body)
                assert r.is_success, (r.status_code, r.text)
                return r.status_code, r.headers, r.json()

        monkeypatch.setattr(ui, "API", LocalAPI)
        apis = {}
        for name, origin, scope in [("default", origin_a, "global"), ("other", origin_b, "project")]:
            browser, key = instances[origin]
            outcome = ui.apply_payload(name, {
                "url": origin, "tenant": "alpha", "user_id": "alice", "key": key, "runtimes": ["trae"],
                "project": str(project), "capture": {"mode": "auto", "scope": scope},
            }, start_worker=lambda *args, **kwargs: None)
            assert outcome["connection"]["url"] == origin
            listed = browser.get("/api/agent-connections?mine=true", headers={"X-Tenant-Id": "alpha"})
            assert listed.json()["count"] == 1
            apis[name] = LocalAPI(origin, "alpha", token=key)

        denied = LocalAPI(origin_b, "alpha", token=instances[origin_a][1])
        cross_instance = denied.browser.get("/sync/skills", headers=denied.headers, params={"user_id": "alice"})
        assert cross_instance.status_code == 401

        source = tmp_path / "report.json"
        source.write_text(json.dumps({"turns": [{"prompt_text": "Project task", "response_text": "Complete"}]}))
        with pytest.raises(ClientError, match="自动上报连接是 other"):
            reporting.report_session(apis["default"], "default", config("default"), runtime="trae",
                                     project=project, source=source)
        delivered = reporting.report_session(apis["other"], "other", config("other"), runtime="trae",
                                             project=project, source=source)
        params = {"external_id": delivered["session_id"], "user_id": "alice"}
        status = "/api/session-intake/push-status"
        missing = apis["default"].browser.get(status, headers=apis["default"].headers, params=params)
        assert missing.status_code == 404 and missing.json()["detail"] == "Session push not found"
        assert apis["other"].request("GET", status, query=params)[2]["items"][0]["ingestion_id"] == (
            delivered["receipt"]["ingestion_id"])
        source.write_text(json.dumps({"turns": [{"prompt_text": "Fallback task", "response_text": "Complete"}]}))
        assert reporting.report_session(apis["default"], "default", config("default"), runtime="trae",
                                        project=other_project, source=source)["reported"]

        set_runtime_capture_scope("default", "trae", scope="project", project=project)
        with pytest.raises(ClientError, match="范围重叠"):
            reporting.report_session(apis["other"], "other", config("other"), runtime="trae",
                                     project=project, source=source)
    finally:
        async def drop():
            async with pool.admin_conn() as conn:
                await conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")

        pool.run(drop())
        pool.close()


@pytest.mark.postgres
def test_developer_key_isolated_by_identity_method_and_tenant(pg_env, tmp_path, monkeypatch):
    async def setup(conn):
        for user in ("alice", "bob"):
            await conn.execute(f"INSERT INTO {pg_env.schema}.console_users(id, record) VALUES($1,$2)",
                               user, json.dumps({"id": user, "status": "active"}))
            await conn.execute(f"INSERT INTO {pg_env.schema}.tenant_memberships VALUES('alpha',$1,$2)",
                               user, json.dumps({"user_id": user, "tenant_id": "alpha", "status": "active",
                                                 "role": "member"}))

    pg_env.tx.run_admin_tx(setup)
    cfg = TeamEvolverConfig(storage_pg_enabled=True, storage_pg_dsn=pg_env.tx.pool._dsn,
                            storage_pg_schema=pg_env.schema, _config_file=str(tmp_path / "config.yaml"))
    registry = _Registry()
    payloads = SessionPayloads(pg_env.tx)
    extras = {"config": cfg, "config_repo": ConfigRepository(pg_env.tx), "console_sessions": Identity(),
              "tenant_registry": registry, "session_payloads": payloads}
    services = build_services(role="api", tx=pg_env.tx, extras=extras)
    browser = TestClient(create_app(services=services))
    browser.cookies.set("teamEvolver_console_session", "test-console-session")
    scope = {"X-Tenant-Id": "alpha"}
    token = "tevc_" + secrets.token_urlsafe(32)
    body = {"label": "development computer", "token_hash": hashlib.sha256(token.encode()).hexdigest()}
    response = browser.post("/api/client-credentials", headers=scope, json=body)
    assert response.status_code == 201, response.text
    credential_id = response.json()["credential_id"]
    assert response.json()["user_id"] == "alice" and "token_hash" not in response.json()
    assert datetime.fromisoformat(response.json()["expires_at"]) - (
        datetime.fromisoformat(response.json()["created_at"])) == timedelta(days=90)
    assert browser.get("/api/client-credentials", headers=scope).json()["items"][0]["credential_id"] == credential_id

    headers = {**scope, "Authorization": f"Bearer {token}"}
    client = TestClient(browser.app)
    path = "/internal/agents/users/register"
    device = {"user_id": "alice", "runtimes": ["codex"], "machine": "work-laptop"}
    assert client.post(path, headers=headers, json={**device, "user_id": "bob"}).status_code == 403
    assert client.post(path, headers=headers, json={**device, "password": "not-allowed"}).status_code == 403
    registered = client.post(path, headers=headers, json=device)
    assert registered.status_code == 200, registered.text
    assert not registered.json()["membership_created"] and not registered.json()["created"]
    mine = browser.get("/api/agent-connections?mine=true", headers=scope).json()["agents"]
    assert [(d["user_id"], d["machine"], d["runtime"]) for d in mine] == [("alice", "work-laptop", "codex")]
    # Exercise the local wizard using the real application routes and temporary profile.
    from teamEvolver.client import ui

    class LocalAPI:
        def __init__(self, url, tenant, *, token, certificate):
            self.headers = {"X-Tenant-Id": tenant, "Authorization": f"Bearer {token}"}

        def request(self, method, path, *, query=None, body=None):
            resp = client.request(method, path, headers=self.headers, params=query, json=body)
            resp.raise_for_status()
            return resp.status_code, resp.headers, resp.json()

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    monkeypatch.setattr(ui, "API", LocalAPI)
    monkeypatch.setattr(ui, "require_ready", lambda *args: None)
    outcome = ui.apply_payload("default", {"url": "http://127.0.0.1:52010", "tenant": "alpha", "user_id": "alice",
                                           "key": token, "runtimes": ["doubao-work"], "pull_skills": False})
    assert outcome["runtimes"] == ["doubao-work"]
    assert {d["runtime"] for d in browser.get("/api/agent-connections?mine=true", headers=scope).json()["agents"]
            } == {"codex", "doubao-work"}
    assert client.get("/sync/skills", headers=headers, params={"user_id": "alice"}).status_code == 200
    assert client.get("/sync/skills", headers=headers, params={"user_id": "bob"}).status_code == 403
    assert client.get("/sync/skills", headers={**headers, "X-Tenant-Id": "default"},
                      params={"user_id": "alice"}).status_code == 401
    assert client.get("/api/skills", headers=headers).status_code == 403
    assert client.post("/sync/skills", headers=headers, params={"user_id": "alice"}).status_code == 403
    payload = {"schema_version": "teamevolver.agent-session.v2", "protocol_version": "2.0",
               "session_id": "scope-test", "runtime": {"type": "codex"}, "runtime_context": {"user_id": "alice"},
               "turns": [{"prompt_text": "Fix the build", "response_text": "Fixed and verified"}]}
    assert client.post("/ingest_session", headers=headers,
                       json={**payload, "runtime": {"type": "managed-agents"}}).status_code == 400
    receipt = client.post("/ingest_session", headers=headers, json=payload)
    assert receipt.status_code == 202, receipt.text
    assert client.post("/ingest_session", headers=headers, json=payload).json()["dedupe"] is True
    params = {"external_id": "scope-test", "user_id": "alice"}
    status = client.get("/api/session-intake/push-status", headers=headers, params=params)
    assert status.json()["items"][0]["ingestion_id"] == receipt.json()["ingestion_id"]
    worker = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers(), extras={
        **extras, "session_ingestion": SessionIngestionDeps(payloads=payloads, stage_runner=_StageRunner()),
    })

    async def run_worker():
        for _ in range(10):
            if await process_once(worker, owner_id="desktop-client-test", tenants=("alpha",)) is None:
                return

    pg_env.tx.pool.run(run_worker())
    archived = client.get("/api/session-intake/push-status", headers=headers, params=params).json()["items"][0]
    assert archived["status"] == "archived" and archived["session_id"]
    # Only the owning identity can reconcile. Inspect the stored original and final archives, never echo text.
    start = "te-client-" + "a" * 64
    native = {**payload, "session_id": start, "runtime_context": {"user_id": "alice", "client_source_id": "b" * 64}}
    assert client.post("/ingest_session", headers=headers, json=native).status_code == 202
    assert client.post("/ingest_session", headers=headers, json={**native, "turns": native["turns"] * 2}
                       ).status_code == 409
    query = {"external_id": start, "user_id": "alice", "batch_starts": start, "source_id": "b" * 64}
    coverage = client.get("/api/session-intake/push-status", headers=headers, params=query).json()["coverage"]
    assert len(coverage[0]["received"]) == 1 and not coverage[0]["archived"]
    pg_env.tx.pool.run(run_worker())
    coverage = client.get("/api/session-intake/push-status", headers=headers, params=query).json()["coverage"]
    assert coverage[0]["received"] == coverage[0]["archived"]
    assert "Fix the build" not in json.dumps(coverage)
    assert client.get("/api/session-intake/push-status", headers=headers, params={**query, "user_id": "bob"}
                      ).status_code == 403
    assert client.get("/api/session-intake/push-status", headers=headers,
                      params={**params, "user_id": "bob"}).status_code == 403
    machine = {**scope, "Authorization": "Bearer tevt_alpha"}
    receipt_path = "/api/session-intake/push-status"
    assert client.get(receipt_path, headers=machine, params=params).json()["items"] == [archived]
    assert client.get(receipt_path, headers={**machine, "X-Tenant-Id": "default"}, params=params).status_code == 403
    assert client.post(receipt_path, headers=machine, params=params).status_code == 403
    assert client.get("/api/skills", headers=machine).status_code == 403
    long_token = "tevc_" + secrets.token_urlsafe(32)
    long_hash = hashlib.sha256(long_token.encode()).hexdigest()
    long_body = {"label": "fixed machine", "token_hash": long_hash}
    for invalid in (0, 91, True, "permanent"):
        rejected = browser.post("/api/client-credentials", headers=scope, json={**long_body, "days": invalid})
        assert rejected.status_code == 400
    permanent = browser.post("/api/client-credentials", headers=scope, json={**long_body, "days": None})
    assert permanent.status_code == 201 and permanent.json()["expires_at"] is None
    permanent_id = permanent.json()["credential_id"]
    listed_keys = browser.get("/api/client-credentials", headers=scope).json()["items"]
    by_id = {row["credential_id"]: row["expires_at"] for row in listed_keys}
    assert by_id == {permanent_id: None, credential_id: response.json()["expires_at"]}
    long_headers = {**scope, "Authorization": f"Bearer {long_token}"}
    assert client.get("/sync/skills", headers=long_headers, params={"user_id": "alice"}).status_code == 200
    assert client.get("/sync/skills", headers={**long_headers, "X-Tenant-Id": "default"},
                      params={"user_id": "alice"}).status_code == 401

    async def change_access(conn, status):
        await conn.execute(f"UPDATE {pg_env.schema}.tenant_memberships SET record="
                           "jsonb_set(record::jsonb, ARRAY['status'], to_jsonb($1::text))::text "
                           "WHERE tenant_id='alpha' AND user_id='alice'", status)

    pg_env.tx.run_admin_tx(lambda conn: change_access(conn, "disabled"))
    assert client.get("/sync/skills", headers=long_headers, params={"user_id": "alice"}).status_code == 401
    pg_env.tx.run_admin_tx(lambda conn: change_access(conn, "active"))
    assert browser.delete(f"/api/client-credentials/{permanent_id}", headers=scope).json() == {"revoked": True}
    assert client.get("/sync/skills", headers=long_headers, params={"user_id": "alice"}).status_code == 401
    assert client.get("/sync/skills", headers=headers, params={"user_id": "alice"}).status_code == 200
    assert browser.delete(f"/api/client-credentials/{credential_id}", headers=scope).json() == {"revoked": True}
    assert client.get("/api/session-intake/push-status", headers=headers, params=params).status_code == 401


@pytest.mark.postgres
def test_worker_schedules_two_native_sessions_not_two_increments(pg_env):
    from datetime import datetime, timezone

    from session_ingestion.projections import session_list_meta
    from session_ingestion.repository import SessionIngestionRepository
    from team_skills.config import DEFAULT_SKILLS_CONFIG
    from team_skills.evolution.schedule import evolution_tick
    from teamEvolver.client.transcripts import Turn, envelope
    from teamEvolver.runtime.repository import WorkerTaskRepository

    tx = pg_env.tx
    configs = ConfigRepository(tx)
    services = build_services(role="worker", tx=tx, extras={"config_repo": configs})

    async def write(conn, supposed_id, doc):
        repo = SessionIngestionRepository(tx)
        await repo.write_session(conn, tenant_id="alpha", session_id=supposed_id, source="push", user_id="alice",
                                 decision="valuable", content_ref=supposed_id, content_hash=supposed_id,
                                 meta=session_list_meta(doc), business_time=doc["business_time"])

    async def setup(conn):
        await conn.execute(f"UPDATE {pg_env.schema}.tenant_configs SET config=$1::jsonb WHERE module='skills'",
                           json.dumps({**DEFAULT_SKILLS_CONFIG, "evolution_trigger_mode": "automatic",
                                       "min_group_sessions": 2, "min_group_users": 1}))
        now = datetime.now(timezone.utc).timestamp()
        for i in range(2):
            doc = envelope("codex", "one-thread", "alice", [Turn(str(i), now, prompts=["prompt"], response="done")])
            await write(conn, f"increment-{i}", doc)

    tx.run_tenant_tx("alpha", setup)
    assert tx.pool.run(evolution_tick(services, tenant_id="alpha")) == {"state": "insufficient_sessions"}

    async def second(conn):
        doc = envelope("claude-code", "different-thread", "alice", [
            Turn("0", datetime.now(timezone.utc).timestamp(), prompts=["prompt"], response="done"),
        ])
        await write(conn, "second-source", doc)

    tx.run_tenant_tx("alpha", second)
    result = tx.pool.run(evolution_tick(services, tenant_id="alpha"))
    assert result["state"] == "enqueued"

    async def read_job(conn):
        return await WorkerTaskRepository(tx).get(conn, task_id=result["job_id"])

    assert tx.run_tenant_tx("alpha", read_job)["kind"] == "skill.evolve"
