"""Content-free Worker diagnostics shared by the service log and console."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import threading
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from ..logging_runtime import event, redact

RETENTION_DAYS = 14
_LEVELS = {"info": logging.INFO, "warning": logging.WARNING, "error": logging.ERROR}
_IDENTIFIERS = {
    "stage", "reason", "validation_error", "expected_key", "batch_id", "model", "finish_reason",
    "response_id", "request_id", "status", "error_code", "error_type", "retry_task_id", "skill_group",
    "failure_origin",
}
_COUNTS = {
    "batch_size", "format_attempt", "output_chars", "input_tokens", "output_tokens", "max_output_tokens",
    "parse_position", "http_status", "group_count", "failed_group_count", "session_count",
    "ready_to_claim_ms", "attempt_elapsed_ms",
}
_context = ContextVar("worker_task_logs", default=None)
logger = logging.getLogger(__name__)


class TaskLogRepository:
    def __init__(self, tx):
        self.tx = tx
        self.table = f"{tx.pool.schema}.task_logs"

    async def append_batch(self, tenant, rows):
        async with self.tx.tenant_tx(tenant) as conn:
            await conn.executemany(
                f"INSERT INTO {self.table} (tenant_id,occurred_at,task_id,task_kind,attempt,event,level,details) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7,$8::jsonb)",
                [(tenant, *row[:-1], json.dumps(row[-1])) for row in rows],
            )

    async def page(self, tenant, *, task_id, level, days, before_id, limit):
        params = [tenant, days]
        filters = ["tenant_id=$1", "occurred_at >= now() - make_interval(days => $2::int)"]
        for column, op, value in (("task_id", "=", task_id), ("level", "=", level), ("id", "<", before_id)):
            if value is not None:
                params.append(value)
                filters.append(f"{column}{op}${len(params)}")
        params.append(limit + 1)
        async with self.tx.tenant_tx(tenant) as conn:
            rows = await conn.fetch(
                f"SELECT id::text,occurred_at,task_id,task_kind,attempt,level,event,details "
                f"FROM {self.table} WHERE {' AND '.join(filters)} "
                f"ORDER BY {self.table}.id DESC LIMIT ${len(params)}", *params,
            )
        items = [dict(row) for row in rows[:limit]]
        for item in items:
            if isinstance(item["details"], str):
                item["details"] = json.loads(item["details"])
        return {"items": items, "next_cursor": items[-1]["id"] if len(rows) > limit else None}

    async def prune(self, tenant):
        async with self.tx.tenant_tx(tenant) as conn:
            await conn.execute(
                f"DELETE FROM {self.table} WHERE tenant_id=$1 AND id IN ("
                f"SELECT id FROM {self.table} WHERE tenant_id=$1 "
                "AND occurred_at < now() - make_interval(days => $2::int) ORDER BY occurred_at,id LIMIT 10000)",
                tenant, RETENTION_DAYS,
            )


class TaskLogBuffer:
    """Best-effort console copy; producers never wait for a PostgreSQL connection."""

    def __init__(self, repository, *, capacity=4096, batch_size=128):
        if capacity < 1 or batch_size < 1:
            raise ValueError("Task log buffer capacity and batch size must be positive")
        self.repository = repository
        self.capacity, self.batch_size = capacity, batch_size
        self._lock = threading.Lock()
        self._queue = deque()
        self._dropped = 0
        self._loop = self._ready = self._writer = None

    def start(self):
        with self._lock:
            if self._writer is not None:
                return
            self._loop = asyncio.get_running_loop()
            self._ready = asyncio.Event()
            self._writer = self._loop.create_task(self._write(), name="worker-task-log-writer")

    def submit(self, tenant, row):
        with self._lock:
            if self._loop is None:
                return  # A late diagnostic still went to the service log.
            if len(self._queue) >= self.capacity:
                self._dropped += 1
                return
            notify = not self._queue
            self._queue.append((tenant, row))
            if notify:
                self._loop.call_soon_threadsafe(self._ready.set)

    async def _write(self):
        while True:
            await self._ready.wait()
            groups = {}
            with self._lock:
                for _ in range(min(self.batch_size, len(self._queue))):
                    tenant, row = self._queue.popleft()
                    groups.setdefault(tenant, []).append(row)
                dropped, self._dropped = self._dropped, 0
                if not self._queue:
                    self._ready.clear()
                closing = self._loop is None
            if dropped:
                event(logger, "worker.task_log_buffer_full", logging.WARNING, dropped_count=dropped)
            if closing and not groups:
                return
            for tenant, rows in groups.items():
                try:
                    async with asyncio.timeout(3):
                        await self.repository.append_batch(tenant, rows)
                except Exception as exc:
                    event(logger, "worker.task_log_write_failed", logging.WARNING, tenant=tenant,
                          error_type=type(exc).__name__, dropped_count=len(rows))
            if closing:
                self._ready.set()

    async def close(self, *, timeout=3.0):
        with self._lock:
            self._loop = None  # Stop accepting rows, even from orphaned synchronous requests.
            writer = self._writer
        if writer is None:
            return
        self._ready.set()
        try:
            await asyncio.wait_for(writer, timeout=timeout)
        except TimeoutError:
            event(logger, "worker.task_log_drain_timeout", logging.WARNING)
        finally:
            with self._lock:
                self._writer = None
                self._queue.clear()
                self._dropped = 0


@contextmanager
def task_log_scope(buffer, task):
    token = _context.set((buffer, task)) if buffer is not None else None
    try:
        yield
    finally:
        if token is not None:
            _context.reset(token)


async def record_task_log(name, level="info", **fields):
    record_task_log_from_thread(name, level, **fields)


def record_task_log_from_thread(name, level="info", **fields):
    """Emit the service event and queue its console copy from any thread."""
    scope = _context.get()
    if scope is None:
        return
    buffer, task = scope
    details = {
        key: value for key, value in fields.items()
        if (key in _COUNTS and (type(value) is int or (type(value) is float and math.isfinite(value))))
        or (key in _IDENTIFIERS and isinstance(value, str) and re.fullmatch(r"[\w.:-]{1,200}", value, re.ASCII)
            and redact(value) == value)
    }
    event(logger, name, _LEVELS[level], tenant=task.tenant_id, task_id=task.task_id,
          task_kind=task.kind, attempt=task.attempt, **details)
    buffer.submit(task.tenant_id, (datetime.now(timezone.utc), task.task_id, task.kind, task.attempt,
                                   name, level, details))
