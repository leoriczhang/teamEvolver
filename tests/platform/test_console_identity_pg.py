"""Real PostgreSQL coverage for the console identity control plane."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from datetime import datetime

import pytest
from fastapi import APIRouter, Request
from starlette.exceptions import HTTPException

from teamEvolver.admin.api import _register_agent_user_routes
from teamEvolver.admin.identity_store import IdentityStore
from teamEvolver.config import TeamEvolverConfig
from teamEvolver.database import SchemaRunner, discover_migrations
from teamEvolver.database.pool import DatabasePool
from teamEvolver.tenants.registry import TenantContext, reset_current_tenant, set_current_tenant


@pytest.fixture
def pg_identity():
    dsn = os.environ.get("TEAMEVOLVER_TEST_PG_DSN", "")
    if not dsn:
        pytest.skip("TEAMEVOLVER_TEST_PG_DSN is not configured")
    schema = f"te_identity_test_{os.getpid()}_{time.time_ns()}"
    runtime = DatabasePool(dsn=dsn, schema=schema, pool_min=1, pool_max=5, ssl="disable")
    try:

        async def setup():
            async with runtime.admin_conn() as conn:
                await conn.execute(f"CREATE SCHEMA {schema}")
                await SchemaRunner(schema=schema).apply(conn)

        runtime.run(setup())
        config = TeamEvolverConfig(
            storage_pg_enabled=True,
            storage_pg_dsn=dsn,
            storage_pg_schema=schema,
            storage_pg_ssl="disable",
        )
        store = IdentityStore(config, runtime=runtime)

        def seed(data):
            data["users"] = [
                {"id": "root", "platform_role": "platform_admin"},
                {"id": "alice", "platform_role": "user"},
            ]

        store.edit_users(seed, actor="test", action="identity.seed")
        store.set_member("default", "root", "tenant_admin", "active", "test")
        store.set_member("default", "alice", "member", "active", "test")
        yield store
    finally:

        async def drop():
            pool = await runtime._ensure_pool()
            async with pool.acquire() as conn:
                await conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")

        runtime.run(drop(), timeout=30)
        runtime.close()


@pytest.mark.postgres
def test_pg_identity_migration_concurrency_and_guards(pg_identity):
    store = pg_identity
    users = {user["id"]: user for user in store.load_registry()["users"]}
    assert users["root"]["platform_role"] == "platform_admin"
    assert users["alice"]["platform_role"] == "user"
    assert store.memberships(user_id="root")[0]["role"] == "tenant_admin"

    store.set_member("alpha", "alice", "tenant_admin", "active", "root")
    token = "browser-session"
    store.session(token, value={"user_id": "root", "expires_at": time.time() + 3600})
    support = store.support("root", token, "alpha", reason="integration test")
    assert store.support("root", token, "alpha")["id"] == support["id"]

    errors = []

    def read():
        try:
            for _ in range(10):
                assert len(store.load_registry()["users"]) == 2
                assert store.memberships(tenant_id="alpha")[0]["user_id"] == "alice"
        except Exception as exc:  # noqa: BLE001 - aggregate thread assertion failures
            errors.append(exc)

    threads = [threading.Thread(target=read) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors

    with pytest.raises(HTTPException) as exc:
        store.edit_users(
            lambda data: next(user for user in data["users"] if user["id"] == "root").update(platform_role="user"),
            actor="root",
        )
    assert exc.value.detail == "LAST_PLATFORM_ADMIN"
    store.session(token, delete=True)
    assert store.support("root", token, "alpha") is None


@pytest.mark.postgres
def test_legacy_agent_connections_stay_in_the_original_tenant(pg_identity, tmp_path):
    store = pg_identity
    migrations = discover_migrations()
    migration = next(item for item in migrations if item.name == "backfill_agent_connection_tenants")
    (tmp_path / migration.path.name).write_text(migration.sql, encoding="utf-8")
    runner = SchemaRunner(schema=store.runtime.schema, schema_dir=tmp_path)

    def device(machine, connected="2026-12-17T00:00:00Z", seen="2026-12-18T00:00:00Z", **extra):
        return {
            "machine": machine, "runtime": "codex", "username": "dev", "project": "original-project",
            "connected_at": connected, "last_seen_at": seen, **extra,
        }

    old = device("old-host")
    still_active_when_beta_joined = device("unproven", seen="2026-12-20T00:00:00Z")
    malformed = device("invalid", connected="2026-02-31T00:00:00Z")
    explicit = device("beta-host", tenant_id="beta")
    same_host = device("already-scoped", tenant_id="alpha")
    duplicate = device("already-scoped")

    def seed(data):
        data["users"].extend([
            {"id": "already-multi", "agent_connections": [
                old, still_active_when_beta_joined, malformed, explicit, duplicate, same_host,
            ]},
            {"id": "not-a-member", "agent_connections": [old]},
        ])
        next(user for user in data["users"] if user["id"] == "alice")["agent_connections"] = [old]

    store.edit_users(seed)
    store.set_member("alpha", "already-multi", "member", "active", "test")
    store.set_member("beta", "already-multi", "member", "disabled", "test")

    async def upgrade():
        async with store.runtime.admin_conn() as conn:
            schema = store.runtime.schema
            # Pretend the seeded rows were already present when this version first ran.
            await conn.execute(f"DELETE FROM {schema}.schema_versions WHERE version = $1", migration.version)
            for tenant_id, created in (("alpha", "2026-12-16T00:00:00Z"), ("beta", "2026-12-20T00:00:00Z")):
                await conn.execute(
                    f"UPDATE {schema}.tenant_memberships "
                    "SET record=jsonb_set(record::jsonb, ARRAY['created_at'], to_jsonb($1::double precision))::text "
                    "WHERE tenant_id=$2 AND user_id='already-multi'",
                    datetime.fromisoformat(created).timestamp(), tenant_id,
                )
            assert (await runner.apply(conn))["applied"] == [migration.version]
            assert (await runner.apply(conn))["applied"] == []

    store.runtime.run(upgrade())
    store.set_member("beta", "alice", "member", "active", "test")
    users = {user["id"]: user for user in store.load_registry()["users"]}
    assert users["alice"]["agent_connections"] == [dict(old, tenant_id="default")]
    assert users["already-multi"]["agent_connections"] == [
        dict(old, tenant_id="alpha"), still_active_when_beta_joined, malformed, explicit, duplicate, same_host,
    ]
    assert users["not-a-member"]["agent_connections"] == [old]

    router = APIRouter()
    _register_agent_user_routes(router, store.config, lambda: store.config)
    connections = next(route.endpoint for route in router.routes if route.path == "/api/agent-connections")

    async def visible_devices(tenant_id):
        token = set_current_tenant(TenantContext(tenant_id))
        try:
            request = Request({"type": "http", "state": {
                "console_user": {"id": "root", "platform_role": "platform_admin"},
            }})
            response = await connections(request, mine=False)
            return sorted((row["user_id"], row["machine"]) for row in json.loads(response.body)["agents"])
        finally:
            reset_current_tenant(token)

    assert asyncio.run(visible_devices("default")) == [("alice", "old-host")]
    assert asyncio.run(visible_devices("alpha")) == [("already-multi", "already-scoped"), ("already-multi", "old-host")]
    assert asyncio.run(visible_devices("beta")) == []
    store.set_member("beta", "already-multi", "member", "active", "test")
    assert asyncio.run(visible_devices("beta")) == [("already-multi", "beta-host")]
