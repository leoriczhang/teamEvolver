"""Upgrade already-deployed Prompt and dialogue schemas without replacing their data."""

import asyncio
import os
from uuid import uuid4

import asyncpg
import pytest

from teamEvolver.database import SchemaRunner, discover_migrations, get_database_pool
from tests.support.postgres import DSN


@pytest.mark.postgres
@pytest.mark.skipif(not DSN, reason="requires PostgreSQL")
@pytest.mark.parametrize("branch", ["prompt", "dialogue"])
def test_upgrade_and_retry_from_published_branch(branch, tmp_path):
    migrations = discover_migrations()
    for migration in migrations:
        path = tmp_path / migration.path.name
        if branch == "dialogue" and migration.version == 27:
            path = tmp_path / "018_dialogue_dimensions.sql"
        elif migration.version > (26 if branch == "prompt" else 17):
            continue
        path.write_bytes(migration.path.read_bytes())

    schema = f"te_upgrade_{os.getpid()}_{uuid4().hex[:12]}"
    pool = get_database_pool(dsn=DSN, schema=schema, ssl="disable")
    runner = SchemaRunner(schema=schema)

    async def upgrade():
        async with pool.admin_conn() as conn:
            return await runner.apply(conn)

    async def exercise():
        async with pool.admin_conn() as conn:
            await conn.execute(f"CREATE SCHEMA {schema}")
            await SchemaRunner(schema=schema, schema_dir=tmp_path).apply(conn)
            await conn.execute("SELECT set_config('app.tenant_id', 'default', false)")
            ledger = f"{schema}.schema_versions"
            before = await conn.fetchrow(f"SELECT * FROM {ledger} WHERE version=18")
            if branch == "dialogue":
                await conn.execute(
                    f"INSERT INTO {schema}.dialogue_dimension_state (tenant_id, job_id, state_key, document)"
                    " VALUES ('default', 'job', 'state', '{}')"
                )
            else:
                await conn.execute(
                    f"INSERT INTO {schema}.session_source_heads"
                    " (tenant_id, source_session_key, snapshot_revision, document)"
                    " VALUES ('default', 'session', 'r1', '{}')"
                )

            pending = (await runner.apply(conn, dry_run=True))["pending"]
            expected = [m.version for m in migrations if (
                m.version > 26 if branch == "prompt" else m.version > 17 and m.version != 27
            )]
            assert pending == expected
            assert await conn.fetchrow(f"SELECT * FROM {ledger} WHERE version=18") == before
            assert not await conn.fetchval(f"SELECT EXISTS (SELECT 1 FROM {ledger} WHERE version=27)")

            if branch == "dialogue":
                # A failed installation of the Prompt tables must restore the original ledger.
                await conn.execute(f"CREATE TABLE {schema}.session_source_heads (blocker int)")
                with pytest.raises(asyncpg.DuplicateTableError):
                    await upgrade()
                assert await conn.fetchrow(f"SELECT * FROM {ledger} WHERE version=18") == before
                assert not await conn.fetchval(f"SELECT EXISTS (SELECT 1 FROM {ledger} WHERE version=27)")
                await conn.execute(f"DROP TABLE {schema}.session_source_heads")

            results = await asyncio.gather(upgrade(), upgrade())
            assert sorted(result["applied"] for result in results) == [[], pending]
            assert (await runner.apply(conn, dry_run=True))["pending"] == []
            version = 27 if branch == "dialogue" else 18
            saved = await conn.fetchrow(f"SELECT * FROM {ledger} WHERE version=$1", version)
            assert all(before[key] == saved[key] for key in ("name", "checksum", "applied_at"))
            if branch == "dialogue":
                assert await conn.fetchval(f"SELECT state_key FROM {schema}.dialogue_dimension_state") == "state"
            else:
                assert await conn.fetchval(f"SELECT source_session_key FROM {schema}.session_source_heads") == "session"

    async def cleanup():
        async with pool.admin_conn() as conn:
            await conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")

    try:
        pool.run(exercise(), timeout=60)
    finally:
        pool.run(cleanup())
        pool.close()
