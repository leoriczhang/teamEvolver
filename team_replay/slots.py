"""Both Replay entry points use the tenant's live execution capacity."""

import asyncio
from contextlib import asynccontextmanager

from teamEvolver.config_runtime import ConfigRepository
from teamEvolver.runtime import HandlerResult
from teamEvolver.runtime.capacity import TenantCapacity


class ReplayCapacityUnavailable(Exception):
    """No execution slot is free; persist the wait instead of occupying the Worker."""

    @staticmethod
    def defer():
        return HandlerResult.defer("replay_capacity_unavailable", backoff_seconds=2)


async def acquire_replay_slot(conn, services, *, tenant_id, owner_id):
    configs = services.extras.get("config_repo") or ConfigRepository(services.tx)
    row = await configs.read_tenant_module(conn, "runtime")
    capacity = TenantCapacity.parse(row.config)
    keys = (f"replay:run:{owner_id}",) if capacity.replay_concurrency is None else (
        f"replay:slot:{index}" for index in range(capacity.replay_concurrency)
    )
    for key in keys:
        fence = await services.leases.acquire(
            conn, tenant_id=tenant_id, resource_key=key, owner_id=owner_id, lease_seconds=60,
        )
        if fence is not None:
            return key, fence
    raise ReplayCapacityUnavailable


@asynccontextmanager
async def replay_slot(task, services):
    """One renewable execution lease per run, independent of how many Cases are in flight."""
    owner = f"{task.owner_id}:{task.task_id}:{task.fence}"
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        slot = await acquire_replay_slot(conn, services, tenant_id=task.tenant_id, owner_id=owner)
    try:
        yield slot, owner
    finally:
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.leases.release(conn, tenant_id=task.tenant_id, resource_key=slot[0],
                                          owner_id=owner, fence=slot[1])


async def execute_with_replay_lease(task, services, slot, owner, execution, *, pulse_seconds=15):
    work = asyncio.create_task(execution)
    try:
        while True:
            completed, _ = await asyncio.wait({work}, timeout=pulse_seconds)
            if completed:
                return work.result()
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.tasks.require_current(conn, task)
                if not await services.leases.heartbeat(
                    conn, tenant_id=task.tenant_id, resource_key=slot[0],
                    owner_id=owner, fence=slot[1], lease_seconds=60,
                ):
                    raise RuntimeError("Replay resource lease lost")
    finally:
        if not work.done():
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
