"""Worker loop: claim → run handler → write fenced result.

Drives the ``worker_tasks`` state machine::

  queued -> running -> succeeded
           -> retry_wait -> queued
           -> waiting_external -> reconciling -> succeeded/failed
           -> failed
           -> cancelled

Invariants enforced here (not in the handler):

- Result writes require the claimed ``owner_id`` + ``fence`` and a live lease;
 an expired or superseded attempt cannot finalize.
- Retries use the fixed 5/30/120s backoff plus jitter and a default cap of 3
 attempts; exhausting the cap fails the task.
- Cancellation before work or at a cooperative checkpoint is not a failure.
 Handlers that reconcile in-flight external effects can opt in to recovery.
- Claiming round-robins across tenants (``worker_tasks`` is RLS-scoped, so each
 claim runs on a tenant-scoped connection) for fairness.

The loop is role-gated: only ``worker``/``all`` run it; the ``api`` role never
starts a handler.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Sequence

from ..observability.task_logs import record_task_log, task_log_scope
from ..tenants.registry import TenantContext, reset_current_tenant, set_current_tenant
from .repository import ClaimedTask, TaskCancelled, TaskLeaseLost
from .services import RuntimeServices
from .tasks import HandlerOutcome, HandlerResult
from .wakeup import watch_jobs

logger = logging.getLogger(__name__)

# Fixed retry backoff schedule in seconds.
RETRY_BACKOFF_SECONDS = (5.0, 30.0, 120.0)
DEFAULT_MAX_ATTEMPTS = 3
# Loop-level recovery (database unavailable) is not a task retry: back off
# 1, 2, 4 … seconds capped here so a short outage resumes promptly.
LOOP_BACKOFF_MAX_SECONDS = 30.0
# Tenant list / scheduled-task refresh cadence.
TENANT_REFRESH_SECONDS = 30.0


def backoff_for_attempt(attempt: int, *, jitter: float = 0.0) -> float:
    """Return the backoff for the *attempt*-th try (1-based), with jitter.

    Attempts beyond the fixed schedule clamp to its last entry. ``jitter`` adds
    up to ``jitter`` fractional seconds of uniform noise to avoid thundering
    herds; callers pass a real random value, tests pass 0 for determinism.
    """
    idx = max(0, min(attempt - 1, len(RETRY_BACKOFF_SECONDS) - 1))
    return RETRY_BACKOFF_SECONDS[idx] + max(0.0, jitter)


@dataclass
class WorkerStats:
    claimed: int = 0
    succeeded: int = 0
    failed: int = 0
    retried: int = 0
    cancelled: int = 0
    reconciling: int = 0
    waiting_external: int = 0
    deferred: int = 0


async def process_once(
    services: RuntimeServices,
    *,
    owner_id: str,
    lease_seconds: float = 60.0,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    tenants: Sequence[str] = ("default",),
    kinds: Sequence[str] | None = None,
    task_ids: Sequence[str] | None = None,
    stats: WorkerStats | None = None,
    rand: Callable[[], float] | None = None,
) -> ClaimedTask | None:
    """Claim and process at most one task across *tenants* (round-robin).

    Returns the claimed task (after its result was written) or ``None`` when no
    tenant had a ready task. Separating this from the loop makes the state
    machine unit-testable without timers.
    """
    if not services.runs_worker:
        raise RuntimeError("process_once requires a worker-capable role")
    stats = stats or WorkerStats()
    rand = rand or (lambda: random.uniform(0.0, 1.0))

    for tenant_id in tenants:
        scope = {"task_ids": task_ids} if task_ids is not None else {}
        claimed = await _claim(services, tenant_id, owner_id=owner_id, lease_seconds=lease_seconds,
                               kinds=kinds, **scope)
        if claimed is None:
            continue
        await _process_claimed(services, claimed, owner_id, lease_seconds, max_attempts, stats, rand)
        return claimed
    return None


async def _process_claimed(services, claimed, owner_id, lease_seconds, max_attempts, stats, rand):
    with task_log_scope(services.extras.get("task_log_buffer"), claimed):
        await _execute_claimed(services, claimed, owner_id, lease_seconds, max_attempts, stats, rand)


async def _execute_claimed(services, claimed, owner_id, lease_seconds, max_attempts, stats, rand):
    stats.claimed += 1
    started_at = time.monotonic()
    await record_task_log("worker.task_started", ready_to_claim_ms=claimed.ready_to_claim_ms)
    reconcile_cancel = claimed.kind in services.registry and getattr(
        services.registry.get(claimed.kind), "reconcile_cancellation", False)
    if claimed.cancel_requested and not reconcile_cancel:
        result = HandlerResult.cancelled()
    else:
        try:
            handler = services.registry.get(claimed.kind)
            token = set_current_tenant(TenantContext(tenant_id=claimed.tenant_id))
            try:
                result = await _run_renewing(handler, claimed, services, owner_id, lease_seconds)
            finally:
                reset_current_tenant(token)
        except TaskCancelled:
            result = HandlerResult.cancelled()
        except TaskLeaseLost:
            await record_task_log("worker.task_lease_lost", "warning")
            return  # Another attempt must recover; this one cannot write a result.
        except Exception as exc:  # noqa: BLE001 - handler errors become task retries
            logger.exception("worker.handler_error", extra={"task_id": claimed.task_id, "kind": claimed.kind})
            await record_task_log("worker.task_handler_error", "error", error_type=type(exc).__name__)
            result = HandlerResult.retry(error_code=f"handler_exception:{type(exc).__name__}")
    try:
        status = await _write(services, claimed, result, owner_id=owner_id,
                              max_attempts=max_attempts, stats=stats, rand=rand)
    except Exception as exc:
        await record_task_log("worker.task_result_write_failed", "error", error_type=type(exc).__name__)
        raise
    if not status:
        await record_task_log("worker.task_lease_lost", "warning")
        return
    # Deferred work may have checkpointed progress; it did not fail.
    level = "error" if status == "failed" else "warning" if result.outcome == HandlerOutcome.RETRY else "info"
    error_code = result.error_code
    if status == "failed":
        error_code = "retries_exhausted" if result.outcome == HandlerOutcome.RETRY else error_code or "handler_failed"
    await record_task_log("worker.task_transition", level, status=status, error_code=error_code,
                          reason=result.outcome, attempt_elapsed_ms=round((time.monotonic() - started_at) * 1000, 1))


@dataclass
class WorkerLane:
    kinds: tuple[str, ...]
    limit: int | None
    changed: asyncio.Event = field(default_factory=asyncio.Event, init=False)

    def configure(self, kinds, limit):
        if (self.kinds, self.limit) != (kinds, limit):
            self.kinds, self.limit = kinds, limit
            self.changed.set()


async def run_lane(services, *, tenant, owner_id, lane, stop_event, on_health,
                   lease_seconds=60.0, idle_sleep=10.0):
    """Claim ready work up to the current tenant limit and drain on stop."""
    async with watch_jobs(services.tx.pool, tenant, lane.changed, lambda: lane.kinds) as wakeup:
        await _run_lane(services, tenant, owner_id, lane, stop_event, on_health,
                        lease_seconds, idle_sleep, wakeup)


async def _run_lane(services, tenant, owner_id, lane, stop_event, on_health, lease_seconds, idle_sleep, wakeup):
    running = set()
    completed = deque()
    stats, failures = WorkerStats(), 0
    stopping = asyncio.create_task(stop_event.wait())

    def observe(task):
        try:
            task.result()
        except Exception:
            logger.exception("worker.result_write_error", extra={"tenant": tenant})
            on_health(False)

    async def pause(timeout=None):
        changed = asyncio.create_task(lane.changed.wait())
        try:
            await asyncio.wait(running | {stopping, changed}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            changed.cancel()
            await asyncio.gather(changed, return_exceptions=True)

    try:
        while not stop_event.is_set():
            lane.changed.clear()
            while completed:
                task = completed.popleft()
                running.remove(task)
                observe(task)
            if lane.limit is not None and len(running) >= lane.limit:
                await pause()
                continue
            try:
                async with services.tx.tenant_tx(tenant) as conn:
                    claimed = await services.tasks.claim(conn, owner_id=owner_id, lease_seconds=lease_seconds,
                                                         kinds=lane.kinds)
                    delay = None
                    if claimed is None and wakeup and wakeup.connected and not lane.changed.is_set():
                        delay = await services.tasks.next_claim_delay(conn, tenant_id=tenant, kinds=lane.kinds)
            except Exception:
                logger.exception("worker.lane_claim_error", extra={"tenant": tenant})
                on_health(False)
                delay = min(LOOP_BACKOFF_MAX_SECONDS, 2 ** min(failures, 5))
                failures += 1
                await asyncio.wait({stopping}, timeout=delay)
                continue
            failures = 0
            on_health(True)
            if claimed is None:
                fallback = idle_sleep if wakeup is None or wakeup.connected else min(idle_sleep, 1)
                await pause(fallback if delay is None else min(fallback, max(0.05, delay)))
                continue
            task = asyncio.create_task(_process_claimed(
                services, claimed, owner_id, lease_seconds, DEFAULT_MAX_ATTEMPTS, stats, random.random,
            ))
            running.add(task)
            task.add_done_callback(completed.append)
            # Let each handler begin renewing its lease even if claim I/O completes immediately.
            await asyncio.sleep(0)
        for task in running:
            try:
                await asyncio.shield(task)
            except Exception:
                observe(task)
    finally:
        stopping.cancel()
        for task in running:
            if not task.done():
                task.cancel()
        await asyncio.gather(stopping, *running, return_exceptions=True)


async def _run_renewing(handler, task, services, owner_id, lease_seconds):
    work = asyncio.create_task(handler(task, services))
    try:
        while True:
            done, _ = await asyncio.wait({work}, timeout=max(0.01, lease_seconds / 3))
            if done:
                return work.result()
            try:
                async with services.tx.tenant_tx(task.tenant_id) as conn:
                    alive = await services.tasks.heartbeat(
                        conn, task_id=task.task_id, owner_id=owner_id,
                        fence=task.fence, lease_seconds=lease_seconds,
                    )
            except Exception as exc:
                await record_task_log("worker.task_heartbeat_failed", "warning", error_type=type(exc).__name__)
                raise TaskLeaseLost("Worker could not verify its lease") from exc
            if not alive:
                raise TaskLeaseLost("Worker attempt lost its lease")
    finally:
        if not work.done():
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)


async def _claim(services: RuntimeServices, tenant_id: str, *, owner_id: str, lease_seconds: float, kinds,
                 **scope):
    async with services.tx.tenant_tx(tenant_id) as conn:
        return await services.tasks.claim(conn, owner_id=owner_id, lease_seconds=lease_seconds, kinds=kinds,
                                          **scope)


async def _write(
    services: RuntimeServices,
    task: ClaimedTask,
    result: HandlerResult,
    *,
    owner_id: str,
    max_attempts: int,
    stats: WorkerStats,
    rand: Callable[[], float],
) -> str | None:
    repo = services.tasks
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        guard = {"task_id": task.task_id, "owner_id": owner_id, "fence": task.fence}
        outcome = result.outcome
        if outcome == HandlerOutcome.SUCCEED:
            if await repo.succeed(conn, result_ref=result.result_ref, **guard):
                stats.succeeded += 1
                return "succeeded"
        elif outcome == HandlerOutcome.FAIL:
            if await repo.fail(conn, error_code=result.error_code or "handler_failed", **guard):
                stats.failed += 1
                return "failed"
        elif outcome == HandlerOutcome.CANCELLED:
            if await repo.mark_cancelled(conn, **guard):
                stats.cancelled += 1
                return "cancelled"
        elif outcome == HandlerOutcome.WAIT_EXTERNAL:
            if await repo.wait_external(conn, upstream_task_id=result.upstream_task_id, **guard):
                stats.waiting_external += 1
                return "waiting_external"
        elif outcome == HandlerOutcome.RECONCILE:
            if await repo.reconcile(conn, **guard):
                stats.reconciling += 1
                return "reconciling"
        elif outcome == HandlerOutcome.DEFER:
            if await repo.defer(conn, backoff_seconds=result.backoff_seconds,
                                error_code=result.error_code, **guard):
                stats.deferred += 1
                return "retry_wait"
        elif outcome == HandlerOutcome.RETRY:
            if task.attempt >= max_attempts:
                if await repo.fail(conn, error_code="retries_exhausted", **guard):
                    stats.failed += 1
                    return "failed"
            else:
                backoff = result.backoff_seconds or backoff_for_attempt(task.attempt, jitter=rand())
                if await repo.retry(conn, backoff_seconds=backoff, error_code=result.error_code, **guard):
                    stats.retried += 1
                    return "retry_wait"
        else:  # pragma: no cover
            raise ValueError(f"unknown handler outcome: {outcome!r}")
    return None


async def run_worker(
    services: RuntimeServices,
    *,
    owner_id: str,
    stop_event: asyncio.Event,
    tenants: Sequence[str] = ("default",),
    tenant_source: Callable[[], Awaitable[Sequence[str]]] | None = None,
    lease_seconds: float = 60.0,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    idle_sleep: float = 1.0,
    kinds: Sequence[str] | None = None,
    on_health: Callable[[bool], None] | None = None,
    schedule_tasks: bool = True,
) -> WorkerStats:
    """Run the worker claim/execute loop until *stop_event* is set.

    Backs off ``idle_sleep`` seconds when a full round of tenants yields nothing,
    so an empty queue does not spin. Stops claiming as soon as the stop event is
    observed.

    ``tenant_source`` (when given) is re-read every refresh interval so tenants
    created after the worker started are claimed without a restart.

    A database outage (claim, refresh or result write raising) must not end the
    loop: the worker reports itself unhealthy through *on_health*, backs off
    (capped exponential) and resumes once PostgreSQL answers again. A task whose
    result could not be written keeps its lease and is reclaimed by the normal
    lease-expiry path.
    """
    stats = WorkerStats()
    active = tuple(tenants)
    last_refresh = 0.0
    failures = 0
    last_tenant = None
    while not stop_event.is_set():
        try:
            now = asyncio.get_running_loop().time()
            if now - last_refresh > TENANT_REFRESH_SECONDS or not last_refresh:
                if tenant_source is not None:
                    active = tuple(await tenant_source())
                last_refresh = now
                scheduler = services.extras.get("scheduled_tasks") if schedule_tasks else None
                for tenant in active if scheduler else ():
                    token = set_current_tenant(TenantContext(tenant_id=tenant))
                    try:
                        await scheduler(tenant)
                    except Exception:
                        logger.exception("worker.schedule_error", extra={"tenant": tenant})
                    finally:
                        reset_current_tenant(token)
            if last_tenant in active:
                offset = active.index(last_tenant) + 1
                active = active[offset:] + active[:offset]
            claimed = await process_once(
                services,
                owner_id=owner_id,
                lease_seconds=lease_seconds,
                max_attempts=max_attempts,
                tenants=active,
                kinds=kinds,
                stats=stats,
            )
            if claimed is not None:
                last_tenant = claimed.tenant_id
        except Exception:  # noqa: BLE001 - infrastructure errors must not end the loop
            failures += 1
            logger.exception("worker.loop_error", extra={"consecutive_failures": failures})
            if on_health is not None:
                on_health(False)
            delay = min(LOOP_BACKOFF_MAX_SECONDS, 2.0 ** (failures - 1)) + random.uniform(0.0, 1.0)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
            continue
        if failures:
            failures = 0
            logger.info("worker.loop_recovered")
            if on_health is not None:
                on_health(True)
        if claimed is None:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=idle_sleep)
            except asyncio.TimeoutError:
                pass
    return stats
