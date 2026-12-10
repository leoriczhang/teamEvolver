"""Operations router factory.

Exposes ``create_router`` for the composition root. Hosts the unified task
(job) interface the fixes in §5.1::

  GET /api/jobs/{job_id}
  POST /api/jobs/{job_id}/cancel
  POST /api/jobs/{job_id}/retry

These read/drive the platform ``worker_tasks`` table through the runtime
``WorkerTaskRepository`` — the only state a job exposes. The router performs no
long work itself : cancel is cooperative and
retry only re-queues a terminally-failed job.

The job is addressed by its ``task_id``; the tenant comes from the bound
``TenantContext`` so RLS scopes every read/write to the caller's tenant — a job
from another tenant is simply not found.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from starlette.exceptions import HTTPException

from ...admin.authorization import require_tenant_admin
from ...tenants.registry import current_tenant_id
from .job_process import install as install_job_process
from .workbench import install as install_workbench

_ACTIVITY_KINDS = {
    "experience": ("skill.experience",),
    "skill": ("skill.evolve", "skill.validate", "ma.skill"),
    "replay": ("replay.run", "dataset.run"),
}
_ACTIVITY_CATEGORY = {kind: category for category, kinds in _ACTIVITY_KINDS.items() for kind in kinds}


def create_router(services=None, *, describe_job=None, task_process=None, **kwargs) -> APIRouter:
    """Return the operations ``APIRouter`` for the composition root to mount.

    ``services`` is the :class:`~teamEvolver.runtime.services.RuntimeServices`
    container the composition root built. When absent (offline route inspection)
    the factory still returns a valid empty-contract router so the composition
    guardrail holds without a live database.
    """
    router = APIRouter(tags=["operations"])
    if services is None:
        return router

    tx = services.tx
    tasks = services.tasks
    install_workbench(router, tx)
    if task_process:
        install_job_process(router, tx, tasks, task_process, _ACTIVITY_CATEGORY)

    def _public(job: dict) -> dict:
        """Project a worker_tasks row to the public job view (no internals)."""
        return {
            "job_id": job["task_id"],
            "kind": job["kind"],
            "status": job["status"],
            "attempt": job["attempt"],
            "cancel_requested": job["cancel_requested"],
            "upstream_task_id": job.get("upstream_task_id") or "",
            "result_ref": job.get("result_ref") or "",
            "error_code": job.get("error_code") or "",
            "created_at": job.get("created_at"),
            "updated_at": job.get("updated_at"),
        }

    async def _load(tenant_id: str, job_id: str) -> dict:
        async def _body(conn):
            return await tasks.get(conn, task_id=job_id)

        job = await _run_tenant(tx, tenant_id, _body)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        return job

    def _activity(job: dict) -> dict:
        public = _public(job)
        public.pop("result_ref")
        return {
            **public, "category": _ACTIVITY_CATEGORY[job["kind"]],
            "subject_id": job.get("subject_id") if job["kind"] in _ACTIVITY_KINDS["replay"] else None,
            "next_check_at": job.get("available_at") if job["status"] in {"retry_wait", "waiting_external"} else None,
        }

    @router.get(
        "/api/jobs/active",
        summary="列出活跃后台任务",
        description="按 category 筛选，用 limit、offset 翻页；has_more 表示还有更多任务。",
    )
    async def active_jobs(category: str = "", limit: int = Query(12, ge=1, le=50), offset: int = Query(0, ge=0)):
        if category and category not in _ACTIVITY_KINDS:
            raise HTTPException(400, "unknown job category")
        tenant_id = current_tenant_id()
        kinds = _ACTIVITY_KINDS[category] if category else tuple(_ACTIVITY_CATEGORY)
        async with tx.tenant_tx(tenant_id) as conn:
            rows = await tasks.list_active(conn, tenant_id=tenant_id, kinds=kinds, limit=limit + 1, offset=offset)
        return {"jobs": [_activity(row) for row in rows[:limit]], "has_more": len(rows) > limit}

    @router.get(
        "/api/jobs/{job_id}/activity",
        summary="查看任务当前进度",
        description="按 job_id 查询活动摘要；有业务进度信息的任务还会返回相应明细。",
    )
    async def job_activity(job_id: str):
        async with tx.tenant_tx(current_tenant_id()) as conn:
            job = await tasks.get(conn, task_id=job_id)
            if job is None or job["kind"] not in _ACTIVITY_CATEGORY:
                raise HTTPException(404, "job not found")
            return {**_activity(job), **(await describe_job(conn, job) if describe_job else {})}

    @router.get(
        "/api/jobs/{job_id}",
        summary="轮询后台任务状态",
        description="使用任务回执中的 job_id 或 status_url。失败时检查 error_code；成功后到相应业务结果接口取产物。",
    )
    async def get_job(job_id: str):  # noqa: ANN202
        tenant_id = current_tenant_id()
        return _public(await _load(tenant_id, job_id))

    @router.post(
        "/api/jobs/{job_id}/cancel",
        summary="请求取消后台任务",
        description="按 job_id 请求取消。请再次读取任务状态来确认是否已停止。",
    )
    async def cancel_job(job_id: str):  # noqa: ANN202
        tenant_id = current_tenant_id()
        await _load(tenant_id, job_id)  # 404 before any write

        async def _body(conn):
            return await tasks.request_cancel(conn, task_id=job_id)

        status = await _run_tenant(tx, tenant_id, _body)
        if status is None:
            # Already terminal: report the current state instead of a spurious error.
            return _public(await _load(tenant_id, job_id))
        return {"job_id": job_id, "status": status, "cancel_requested": True}

    @router.post(
        "/api/jobs/{job_id}/retry",
        summary="重新排队后台任务",
        description="对允许重试的任务按 job_id 请求重新入队，随后轮询任务状态。",
    )
    async def retry_job(job_id: str):  # noqa: ANN202
        tenant_id = current_tenant_id()
        job = await _load(tenant_id, job_id)
        if job["status"] != "failed":
            raise HTTPException(
                status_code=409,
                detail=f"only a failed job can be retried (status={job['status']})",
            )

        async def _body(conn):
            return await tasks.requeue(conn, task_id=job_id)

        status = await _run_tenant(tx, tenant_id, _body)
        if status is None:  # raced to a non-failed state between read and write
            raise HTTPException(status_code=409, detail="job is no longer failed")
        return {"job_id": job_id, "status": status}

    @router.post(
        "/api/jobs/session-analysis/resume",
        summary="恢复待处理的会话分析",
        description="用 limit 限制本次处理数量，响应的 resumed 表示实际恢复的数量。",
    )
    async def resume_session_analysis(request: Request, limit: int = Query(24, ge=1, le=100)):
        require_tenant_admin(getattr(request.state, "console_user", None))
        async with tx.tenant_tx(current_tenant_id()) as conn:
            resumed = await tasks.resume_parked_analysis(conn, limit=limit)
        return {"resumed": resumed}

    return router


async def _run_tenant(tx, tenant_id: str, body):
    """Run ``await body(conn)`` inside one tenant-scoped transaction.

    Mirrors ``TransactionManager.run_tenant_tx`` but stays on the event loop the
    request handler already runs on (the pool's own IO thread owns the asyncpg
    connection; the handler only awaits the result).
    """
    async with tx.tenant_tx(tenant_id) as conn:
        return await body(conn)
