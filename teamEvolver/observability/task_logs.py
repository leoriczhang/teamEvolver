"""Content-free Worker diagnostics shared by the service log and console."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar

from ..logging_runtime import event, redact

RETENTION_DAYS = 14
_LEVELS = {"info": logging.INFO, "warning": logging.WARNING, "error": logging.ERROR}
_IDENTIFIERS = {
    "stage", "reason", "validation_error", "expected_key", "batch_id", "model", "finish_reason",
    "response_id", "request_id", "status", "error_code", "error_type", "retry_task_id", "skill_group",
}
_COUNTS = {
    "batch_size", "format_attempt", "output_chars", "input_tokens", "output_tokens", "max_output_tokens",
    "parse_position", "http_status", "group_count", "failed_group_count", "session_count",
}
_context = ContextVar("worker_task_logs", default=None)
logger = logging.getLogger(__name__)


class TaskLogRepository:
    def __init__(self, tx):
        self.tx = tx
        self.table = f"{tx.pool.schema}.task_logs"

    async def append(self, task, level, name, details):
        async with self.tx.tenant_tx(task.tenant_id) as conn:
            await conn.execute(
                f"INSERT INTO {self.table} (tenant_id,task_id,task_kind,attempt,level,event,details) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb)",
                task.tenant_id, task.task_id, task.kind, task.attempt, level, name, json.dumps(details),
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


@contextmanager
def task_log_scope(repository, task):
    token = _context.set((repository, task)) if repository is not None else None
    try:
        yield
    finally:
        if token is not None:
            _context.reset(token)


async def record_task_log(name, level="info", **fields):
    scope = _context.get()
    if scope is None:
        return
    repository, task = scope
    details = {
        key: value for key, value in fields.items()
        if (key in _COUNTS and type(value) in (int, float))
        or (key in _IDENTIFIERS and isinstance(value, str) and re.fullmatch(r"[\w.:-]{1,200}", value, re.ASCII)
            and redact(value) == value)
    }
    event(logger, name, _LEVELS[level], tenant=task.tenant_id, task_id=task.task_id,
          task_kind=task.kind, attempt=task.attempt, **details)
    try:
        # The service log remains available if the database is unavailable.
        async with asyncio.timeout(3):
            await repository.append(task, level, name, details)
    except Exception as exc:
        event(logger, "worker.task_log_write_failed", logging.WARNING, task_id=task.task_id,
              error_type=type(exc).__name__)
