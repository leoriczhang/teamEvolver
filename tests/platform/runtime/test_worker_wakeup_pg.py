"""Committed work wakes idle worker lanes across database connections."""

import asyncio

import pytest

from teamEvolver.runtime import HandlerResult, WorkerTaskRepository, build_services
from teamEvolver.runtime.worker import WorkerLane, run_lane


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_commit_wakes_idle_lane_without_waiting_for_poll(pg_env, monkeypatch):
    listening, processed, stop = asyncio.Event(), asyncio.Event(), asyncio.Event()
    seen = []

    async def handle(task, services):
        seen.append(task.task_id)
        if task.task_id == "committed":
            processed.set()
        return HandlerResult.succeed()

    services = build_services(role="worker", tx=pg_env.tx, handlers={"session.archive": handle})

    original = WorkerTaskRepository.next_claim_delay

    async def ready_delay(self, *args, **kwargs):
        value = await original(self, *args, **kwargs)
        listening.set()  # Only called after LISTEN; the 1s disconnected fallback cannot mask a broken trigger.
        return value

    monkeypatch.setattr(WorkerTaskRepository, "next_claim_delay", ready_delay)
    lane = asyncio.create_task(run_lane(
        services, tenant="alpha", owner_id="listener", lane=WorkerLane(("session.archive",), 1),
        stop_event=stop, on_health=lambda _: None, idle_sleep=30,
    ))
    try:
        await asyncio.wait_for(listening.wait(), timeout=4)
        async with pg_env.tx.tenant_tx("beta") as conn:
            await services.tasks.enqueue(conn, tenant_id="beta", task_id="other-tenant", kind="session.archive")
        with pytest.raises(ValueError, match="rollback"):
            async with pg_env.tx.tenant_tx("alpha") as conn:
                await services.tasks.enqueue(conn, tenant_id="alpha", task_id="rolled-back", kind="session.archive")
                raise ValueError("rollback")
        async with pg_env.tx.tenant_tx("alpha") as conn:
            await services.tasks.enqueue(conn, tenant_id="alpha", task_id="committed", kind="session.archive")
        await asyncio.wait_for(processed.wait(), timeout=2)
    finally:
        stop.set()
        await asyncio.wait_for(lane, timeout=4)
    assert seen == ["committed"]


@pytest.mark.postgres
@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["delayed", "released", "fallback"])
async def test_worker_wakes_for_due_time_released_resources_and_missing_notifications(pg_env, monkeypatch, mode):
    import time
    from contextlib import asynccontextmanager

    if mode == "fallback":
        @asynccontextmanager
        async def unavailable():
            raise OSError("Listener is unavailable")
            yield

        monkeypatch.setattr(pg_env.tx.pool, "notification_conn", unavailable)

    idle, done, stop = asyncio.Event(), asyncio.Event(), asyncio.Event()
    started = []

    async def handle(task, services):
        started.append(time.monotonic())
        done.set()
        return HandlerResult.succeed()

    services = build_services(role="worker", tx=pg_env.tx, handlers={"session.archive": handle})
    if mode == "released":
        async with pg_env.tx.tenant_tx("alpha") as conn:
            fence = await services.leases.acquire(conn, tenant_id="alpha", resource_key="queue-resource",
                                                 owner_id="holder", lease_seconds=60)
            await services.tasks.enqueue(conn, tenant_id="alpha", task_id="work", kind="session.archive",
                                         exclusive_resource="queue-resource")
    lane = asyncio.create_task(run_lane(
        services, tenant="alpha", owner_id="listener", lane=WorkerLane(("session.archive",), 1),
        stop_event=stop, on_health=lambda ok: idle.set() if ok else None, idle_sleep=30,
    ))
    try:
        await asyncio.wait_for(idle.wait(), timeout=4)
        initial = time.monotonic()
        async with pg_env.tx.tenant_tx("alpha") as conn:
            if mode == "released":
                assert await services.leases.release(conn, tenant_id="alpha", resource_key="queue-resource",
                                                     owner_id="holder", fence=fence)
            else:
                await services.tasks.enqueue(conn, tenant_id="alpha", task_id="work", kind="session.archive",
                                             available_in_seconds=0.18 if mode == "delayed" else 0)
        await asyncio.wait_for(done.wait(), timeout=2)
    finally:
        stop.set()
        await asyncio.wait_for(lane, timeout=4)
    assert len(started) == 1
    if mode == "delayed":
        assert started[0] - initial >= 0.16
