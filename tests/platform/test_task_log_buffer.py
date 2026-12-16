"""Diagnostic database latency and backpressure never stop Worker progress."""

import asyncio
from types import SimpleNamespace

import pytest

from teamEvolver.observability.task_logs import (
    TaskLogBuffer,
    record_task_log,
    record_task_log_from_thread,
    task_log_scope,
)
from teamEvolver.runtime import HandlerResult, build_lifecycle, build_services, process_once
from tests.support.runtime import _DB, _Clock, _FakeTx


@pytest.mark.asyncio
async def test_worker_and_judge_finish_before_blocked_diagnostics_commit():
    writing, commit, done = asyncio.Event(), asyncio.Event(), asyncio.Event()
    batches = []

    class BlockedRepo:
        async def append_batch(self, tenant, rows):
            writing.set()
            await commit.wait()
            batches.append((tenant, rows))

    writer = TaskLogBuffer(BlockedRepo())
    tx = _FakeTx(_DB(clock=_Clock()))

    async def handler(task, services):
        await writing.wait()
        await asyncio.to_thread(record_task_log_from_thread, "judge.example", reason="safe")
        return HandlerResult.succeed()

    services = build_services(role="worker", tx=tx, handlers={"skill.evolve": handler},
                              extras={"task_log_buffer": writer})
    async with tx.tenant_tx("alpha") as conn:
        await services.tasks.enqueue(conn, tenant_id="alpha", task_id="work", kind="skill.evolve")

    async def run(_):
        await process_once(services, owner_id="worker", tenants=["alpha"])
        done.set()

    lifecycle = build_lifecycle(services, worker_main=run)
    await lifecycle.startup()
    try:
        await asyncio.wait_for(done.wait(), timeout=1)
        async with tx.tenant_tx("alpha") as conn:
            assert (await services.tasks.get(conn, task_id="work"))["status"] == "succeeded"
        assert not batches
    finally:
        commit.set()
        await lifecycle.shutdown()
    assert [tenant for tenant, _ in batches] == ["alpha", "alpha"]
    assert [row[4] for _, rows in batches for row in rows] == [
        "worker.task_started", "judge.example", "worker.task_transition",
    ]


@pytest.mark.asyncio
async def test_log_buffer_bounds_memory_and_warns_without_dropping_service_logs(caplog):
    batches = []

    class Repo:
        async def append_batch(self, tenant, rows):
            batches.append((tenant, rows))

    writer = TaskLogBuffer(Repo(), capacity=3, batch_size=3)
    writer.start()
    try:
        for idx, tenant in enumerate(("alpha", "beta", "alpha", "beta")):
            task = SimpleNamespace(tenant_id=tenant, task_id=str(idx), kind="skill.validate", attempt=1)
            with task_log_scope(writer, task):
                await record_task_log("test.diagnostic", "warning")
    finally:
        await writer.close()
    assert [(tenant, [row[1] for row in rows]) for tenant, rows in batches] == [("alpha", ["0", "2"]), ("beta", ["1"])]
    assert caplog.messages.count("test.diagnostic") == 4
    assert next(record for record in caplog.records if record.message == "worker.task_log_buffer_full").fields == {
        "dropped_count": 1,
    }


@pytest.mark.asyncio
async def test_db_outage_does_not_hold_open_worker_shutdown(caplog):
    writing = asyncio.Event()

    class UnavailableRepo:
        async def append_batch(self, tenant, rows):
            writing.set()
            await asyncio.Event().wait()

    writer = TaskLogBuffer(UnavailableRepo())
    writer.start()
    task = SimpleNamespace(tenant_id="alpha", task_id="one", kind="skill.validate", attempt=1)
    with task_log_scope(writer, task):
        await record_task_log("test.outage", "warning")
    await asyncio.wait_for(writing.wait(), timeout=1)
    await asyncio.wait_for(writer.close(timeout=0.01), timeout=1)
    assert "worker.task_log_drain_timeout" in caplog.messages
