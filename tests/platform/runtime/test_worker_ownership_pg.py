"""Worker ownership and cooperative cancellation use real fenced transactions."""

import asyncio

import pytest

from teamEvolver.database import SchemaRunner, discover_migrations
from teamEvolver.observability.task_logs import TaskLogBuffer, TaskLogRepository
from teamEvolver.runtime import HandlerResult, WorkerStats, WorkerTaskRepository, build_services, process_once


@pytest.mark.postgres
@pytest.mark.parametrize("change", ["cancel", "replace", "expire_before_result", "handler_fault"])
def test_only_current_attempt_can_finalize_and_control_flow_is_not_a_retry(pg_env, change):
    started, continue_work = asyncio.Event(), asyncio.Event()
    observed, stats = [], WorkerStats()
    logs = TaskLogRepository(pg_env.tx)
    writer = TaskLogBuffer(logs)

    async def handler(task, services):
        started.set()
        await continue_work.wait()
        if change == "handler_fault":
            raise ValueError("A real execution error")
        if change != "expire_before_result":
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.tasks.require_current(conn, task)
        observed.append("completed")
        return HandlerResult.succeed("late-result")

    services = build_services(role="worker", tx=pg_env.tx, handlers={"session.pull": handler},
                              extras={"task_log_buffer": writer})

    async def run():
        async with pg_env.tx.tenant_tx("alpha") as conn:
            await services.tasks.enqueue(conn, tenant_id="alpha", task_id="job", kind="session.pull")
        writer.start()
        first = asyncio.create_task(process_once(services, owner_id="first", tenants=("alpha",), stats=stats))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            async with pg_env.tx.tenant_tx("alpha") as conn:
                if change == "cancel":
                    assert await services.tasks.request_cancel(conn, task_id="job") == "running"
                elif change in ("replace", "expire_before_result"):
                    await conn.execute(f"UPDATE {pg_env.schema}.worker_tasks SET lease_until=now()-interval '1s'")
                    if change == "replace":
                        second = await services.tasks.claim(conn, owner_id="replacement", lease_seconds=60)
                        assert second and second.fence == 2
        finally:
            continue_work.set()
            try:
                await asyncio.wait_for(first, timeout=5)
            finally:
                await writer.close()
        async with pg_env.tx.tenant_tx("alpha") as conn:
            row = await services.tasks.get(conn, task_id="job")
        events = (await logs.page("alpha", task_id="job", level=None, days=1, before_id=None, limit=20))["items"]
        assert row["result_ref"] == ""
        if change == "handler_fault":
            assert row["status"] == "retry_wait" and stats.retried == 1
            assert any(e["event"] == "worker.task_handler_error" and e["level"] == "error" for e in events)
            return
        assert stats.failed == stats.retried == 0
        assert not any(e["level"] == "error" for e in events)
        if change == "cancel":
            assert row["status"] == "cancelled" and row["error_code"] == "" and stats.cancelled == 1
        else:
            assert row["status"] == "running"
            assert row["owner_id"] == ("replacement" if change == "replace" else "first")
            assert any(e["event"] == "worker.task_lease_lost" for e in events)
        assert observed == (["completed"] if change == "expire_before_result" else [])

    pg_env.tx.pool.run(run())


@pytest.mark.postgres
def test_upgrade_marks_existing_ma_jobs_without_crossing_tenants(pg_env, tmp_path):
    migrations = discover_migrations()
    added = next(migration for migration in migrations if migration.version == 35)
    for migration in migrations:
        if migration.version < added.version:
            (tmp_path / migration.path.name).write_text(migration.sql)

    async def run():
        repo = WorkerTaskRepository(pg_env.tx)
        # Recreate a v34 installation with pre-existing jobs, then apply the upgrade as the non-bypass app role.
        async with pg_env.tx.admin_tx() as conn:
            await conn.execute(f"ALTER TABLE {pg_env.schema}.worker_tasks DROP COLUMN exclusive_resource")
            await conn.execute(f"DELETE FROM {pg_env.schema}.schema_versions WHERE version >= $1", added.version)
        for tenant in ("alpha", "beta"):
            async with pg_env.tx.tenant_tx(tenant) as conn:
                await conn.executemany(
                    f"INSERT INTO {pg_env.schema}.worker_tasks(tenant_id, task_id, kind, subject_type, subject_id) "
                    "VALUES($1,$2,$3,'ma_connection','shared-name')",
                    [(tenant, "legacy-ma", "ma.reconcile"), (tenant, "legacy-prompt", "ma.prompt")],
                )
        (tmp_path / added.path.name).write_text(added.sql)
        async with pg_env.tx.admin_tx() as conn:
            assert (await SchemaRunner(schema=pg_env.schema, schema_dir=tmp_path).apply(conn))["applied"] == [35]
        for tenant in ("alpha", "beta"):
            async with pg_env.tx.tenant_tx(tenant) as conn:
                await conn.execute(
                    f"INSERT INTO {pg_env.schema}.resource_leases(tenant_id,resource_key,owner_id,lease_until) "
                    "VALUES($1,'ma-connection:shared-name','active-owner', now()+interval '30s')", tenant,
                )
                claimed = await repo.claim(conn, owner_id="new-worker", lease_seconds=30)
                assert claimed and claimed.task_id == "legacy-prompt"
                assert await repo.claim(conn, owner_id="new-worker", lease_seconds=30) is None
                waiting = await repo.get(conn, task_id="legacy-ma")
                assert waiting["status"] == "queued" and waiting["attempt"] == 0

    pg_env.tx.pool.run(run())
