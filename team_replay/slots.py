"""Both Replay entry points use the tenant's live execution capacity."""

from teamEvolver.config_runtime import ConfigRepository
from teamEvolver.runtime.capacity import TenantCapacity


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
    return None
