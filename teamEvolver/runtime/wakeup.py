"""One transient PostgreSQL listener per worker loop; job rows stay authoritative."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from contextlib import asynccontextmanager

logger = logging.getLogger(__name__)
_hubs = {}


def _route(value):
    return hashlib.md5(value.encode(), usedforsecurity=False).hexdigest()


class _JobWakeup:
    def __init__(self, pool):
        self.pool = pool
        self.listeners = {}
        self.connected = False
        self.task = asyncio.create_task(self._listen(), name="worker-postgres-wakeup")

    def _receive(self, _conn, _pid, _channel, payload):
        tenant, sep, kind = payload.partition(":")
        if sep and kind:
            for event, kinds in self.listeners.get(tenant, {}).items():
                if kind in kinds():
                    event.set()

    def _rescan(self):
        for group in self.listeners.values():
            for event in group:
                event.set()

    async def _listen(self):
        delay = 1
        while True:
            try:
                async with self.pool.notification_conn() as conn:
                    closed = asyncio.Event()
                    conn.add_termination_listener(lambda _: closed.set())
                    await conn.add_listener("te_job_" + _route(self.pool.schema), self._receive)
                    self.connected, delay = True, 1
                    # Inspect persisted state after LISTEN, including after reconnect.
                    self._rescan()
                    await closed.wait()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if delay == 1:
                    logger.warning("worker.notification_listener_unavailable error_type=%s", type(exc).__name__)
            finally:
                self.connected = False
                self._rescan()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 15)


@asynccontextmanager
async def watch_jobs(pool, tenant, changed, kinds):
    """Subscribe a lane without tying up a query-pool connection per tenant."""
    if not hasattr(pool, "notification_conn"):
        yield None
        return
    key = pool, asyncio.get_running_loop()
    hub = _hubs.get(key)
    if hub is None:
        hub = _hubs[key] = _JobWakeup(pool)
    tenant_key = _route(tenant)
    hub.listeners.setdefault(tenant_key, {})[changed] = kinds
    try:
        yield hub
    finally:
        group = hub.listeners[tenant_key]
        group.pop(changed)
        if not group:
            hub.listeners.pop(tenant_key)
        if not hub.listeners:
            _hubs.pop(key)
            hub.task.cancel()
            await asyncio.gather(hub.task, return_exceptions=True)
