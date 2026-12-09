"""Stream only persisted task checkpoints, with no transaction held between reads."""

import asyncio
import json
from datetime import date, datetime, time, timedelta
from time import monotonic
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from starlette.exceptions import HTTPException

from ...tenants.registry import current_tenant_id

_TERMINAL = {"succeeded", "failed", "cancelled"}
_STREAM_SECONDS = 45
_REFRESH_SECONDS = 2
_ZONE = ZoneInfo("Asia/Shanghai")


def install(router: APIRouter, tx, tasks, process, kinds):
    async def load(conn, job_id):
        job = await tasks.get(conn, task_id=job_id)
        if not job or job["kind"] not in kinds:
            raise HTTPException(404, "job not found")
        return job

    async def snapshot(tenant, job_id):
        async with tx.tenant_tx(tenant) as conn:
            job = await load(conn, job_id)
            return {"status": job["status"], "attempt": job["attempt"], "error_code": job["error_code"],
                    **(await process.events(conn, job))}

    @router.get("/api/jobs/history")
    async def history(start: date, end: date, limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0)):
        if end < start or (end - start).days >= 31 or end == date.max:
            raise HTTPException(400, "invalid job history range")
        tenant = current_tenant_id()
        async with tx.tenant_tx(tenant) as conn:
            return await process.history(
                conn, tenant, datetime.combine(start, time.min, _ZONE),
                datetime.combine(end + timedelta(days=1), time.min, _ZONE), offset, limit,
            )

    @router.get("/api/jobs/{job_id}/activity/checkpoints")
    async def checkpoints(job_id: str, before_at: datetime | None = None, before_id: str = Query("", max_length=1024)):
        if bool(before_at) != bool(before_id) or (before_at and before_at.utcoffset() is None):
            raise HTTPException(400, "invalid checkpoint cursor")
        async with tx.tenant_tx(current_tenant_id()) as conn:
            return await process.events(conn, await load(conn, job_id), before_at, before_id)

    @router.get("/api/jobs/{job_id}/activity/events")
    async def events(job_id: str, request: Request):
        tenant = current_tenant_id()
        initial = await snapshot(tenant, job_id)

        async def messages():
            data = initial
            last = None
            end_at = monotonic() + _STREAM_SECONDS
            while True:
                if data != last:
                    yield f"data: {json.dumps(jsonable_encoder(data), ensure_ascii=False)}\n\n"
                    last = data
                else:
                    yield ": heartbeat\n\n"
                if data["status"] in _TERMINAL or monotonic() >= end_at:
                    return
                await asyncio.sleep(_REFRESH_SECONDS)
                if await request.is_disconnected():
                    return
                try:
                    data = await snapshot(tenant, job_id)
                except (HTTPException, OSError):
                    return

        return StreamingResponse(messages(), media_type="text/event-stream", headers={
            "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no",
        })

    @router.get("/api/jobs/{job_id}/activity/sources")
    async def sources(job_id: str, limit: int = Query(25, ge=1, le=50), offset: int = Query(0, ge=0)):
        async with tx.tenant_tx(current_tenant_id()) as conn:
            return await process.sources(conn, await load(conn, job_id), offset, limit)
