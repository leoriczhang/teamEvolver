"""Short transaction acceptance and PG reads for Skill mining jobs."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from .. import config
from ..artifacts import MAX_ARTIFACT_BYTES, _artifact_path, _job_metadata, _payload, artifact_job_id
from ..presentation import metadata
from ..presentation import read as read_view
from ..repository import MiningRevisionConflict
from ..settings import pipeline_settings, reset_prompt, settings_payload, update_settings
from ..storage import PgMiningFileStore
from ..task_io import State, accept
from .context import Context, read_body, translate


def router(services):
    routes = APIRouter()
    ctx = Context(services)

    async def owned_job(repository, job_id, settings):
        job = await asyncio.to_thread(repository.backend.load_job, job_id)
        if not job or job.get("_deleted"):
            raise KeyError(job_id)
        if job.get("account") != settings.miner_config["account_id"]:
            raise HTTPException(403, "TENANT_ACCOUNT_MISMATCH")
        return job

    @routes.get(
        "/api/mining/config",
        summary="查看 Skill 挖掘引擎能力",
        description="返回引擎名称、默认轮数及允许范围，用于配置新任务。",
    )
    async def mining_config(request: Request):
        settings = await ctx.settings(request)
        defaults = pipeline_settings(settings.config)
        return {"engine": "ov_compile", "max_rounds_default": defaults["max_rounds"], "max_rounds_range": [1, 5],
                "runtime_timeout_seconds_default": defaults["runtime_timeout_seconds"],
                "runtime_timeout_seconds_range": [60, 7200], "rounds_mode": "orchestrated",
                "human_checkpoints_supported": True,
                "compile_model": {"configuration_source": "openviking_server", "editable_here": False}}

    @routes.get(
        "/api/mining/settings",
        summary="读取 Skill 挖掘策略",
        description="查看当前租户的阶段设置和 revision，供修改前核对。",
    )
    async def get_settings(request: Request):
        current = await ctx.settings(request)
        return {**settings_payload(current.config), "revision": current.revision}

    async def change_settings(request, stage_id=None):
        await ctx.settings(request)
        body = await read_body(request)
        revision = body.pop("expected_revision", None)
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise HTTPException(400, "expected_revision must be a non-negative integer")
        try:
            async with services.tx.tenant_tx(ctx.tenant) as conn:
                current = await config.load(services, conn)
                value = current.config
                payload = reset_prompt(value, stage_id) if stage_id else update_settings(value, body)
                saved = await config.save(services, conn, value, expected_revision=revision)
            return {**payload, "revision": saved.revision}
        except (ValueError, KeyError, MiningRevisionConflict) as exc:
            raise translate(exc) from exc

    @routes.post(
        "/api/mining/settings",
        summary="更新 Skill 挖掘策略",
        description="提交修改后的设置，使用返回的配置核对生效结果。",
    )
    async def save_settings(request: Request):
        return await change_settings(request)

    @routes.post(
        "/api/mining/prompts/{stage_id}/reset",
        summary="还原指定挖掘阶段的提示词",
        description="用 stage_id 指定要恢复默认值的阶段，返回修改后的设置。",
    )
    async def reset_settings(stage_id: str, request: Request):
        return await change_settings(request, stage_id)

    @routes.get(
        "/api/mining/jobs",
        summary="浏览 Skill 挖掘任务",
        description="返回当前范围内的任务及 summary；选择 job_id 查看任务详情与产物。",
    )
    async def jobs(request: Request):
        await ctx.settings(request)
        repository = ctx.repo()
        def read():
            rows = repository.list_jobs()
            public = [metadata(row) for row in rows]
            return {"jobs": public, "summary": repository.summary(public)}
        return await asyncio.to_thread(read)

    @routes.post(
        "/api/mining/jobs", status_code=202,
        summary="开始一次 Skill 挖掘",
        description="提交来源及任务参数，后台依据当前配置产出 Skill 草稿。",
    )
    async def create(request: Request):
        settings = await ctx.settings(request)
        body = await read_body(request, 128 * 1024)
        return await accept(request, services, "job.create", body, settings)

    @routes.get(
        "/api/mining/jobs/{job_id}",
        summary="查看 Skill 挖掘进展",
        description="按 job_id 读取状态和产物信息。若需异步刷新，返回 202 和任务回执。",
    )
    async def detail(job_id: str, request: Request):
        settings = await ctx.settings(request)
        try:
            job, view = await read_view(services, ctx.tenant, job_id)
            if job.get("account") != settings.miner_config["account_id"]:
                raise HTTPException(403, "TENANT_ACCOUNT_MISMATCH")
            if view is not None:
                return {"ok": True, "job": view}
            receipt = await accept(request, services, "job.detail", {}, settings, job_id=job_id)
            return JSONResponse(receipt, status_code=202)
        except (KeyError, ValueError, FileNotFoundError) as exc:
            raise translate(exc) from exc

    async def command(request, job_id, operation, maximum=1024 * 1024):
        settings = await ctx.settings(request)
        body = await read_body(request, maximum)
        repository = ctx.repo()
        try:
            await owned_job(repository, job_id, settings)
        except (KeyError, ValueError) as exc:
            raise translate(exc) from exc
        return await accept(request, services, operation, body, settings, job_id=job_id)

    @routes.post(
        "/api/mining/jobs/{job_id}/resume", status_code=202,
        summary="恢复中断的挖掘任务",
        description="用原 job_id 提交恢复操作，跟踪回执即可核对后续状态。",
    )
    async def resume(job_id: str, request: Request):
        return await command(request, job_id, "job.resume")

    @routes.post(
        "/api/mining/jobs/{job_id}/supplements", status_code=202,
        summary="为挖掘任务补充材料",
        description="对指定 job_id 提交新增资料，返回处理此次补充的后台任务。",
    )
    async def supplements(job_id: str, request: Request):
        return await command(request, job_id, "job.supplements", 30 * 1024 * 1024)

    @routes.post(
        "/api/mining/jobs/{job_id}/continue", status_code=202,
        summary="继续下一步 Skill 挖掘",
        description="对现有任务提交继续操作，保留同一 job_id 跟踪后续产出。",
    )
    async def continue_job(job_id: str, request: Request):
        return await command(request, job_id, "job.continue")

    @routes.post(
        "/api/mining/jobs/{job_id}/finish", status_code=202,
        summary="请求完成 Skill 挖掘",
        description="对指定任务提交收尾操作，按回执核对最终状态和产物。",
    )
    async def finish(job_id: str, request: Request):
        return await command(request, job_id, "job.finish")

    @routes.post(
        "/api/mining/jobs/{job_id}/stop", status_code=202,
        summary="请求停止 Skill 挖掘",
        description="按 job_id 提交停止操作，等待后台处理后回读任务状态。",
    )
    async def stop(job_id: str, request: Request):
        return await command(request, job_id, "job.stop")

    @routes.delete(
        "/api/mining/jobs/{job_id}", status_code=202,
        summary="删除 Skill 挖掘任务",
        description="按 job_id 提交删除操作，用回执确认删除是否完成。",
    )
    async def delete(job_id: str, request: Request):
        return await command(request, job_id, "job.delete")

    @routes.get(
        "/api/mining/artifacts/content",
        summary="读取挖掘产物内容",
        description="传入任务产物的 path，读取其类型与文件内容。",
    )
    async def artifact(request: Request, path: str):
        settings = await ctx.settings(request)
        repository = ctx.repo()
        try:
            job_id = artifact_job_id(path)
            job = await owned_job(repository, job_id, settings)
        except (KeyError, ValueError) as exc:
            raise translate(exc) from exc
        def read():
            parts, _, kind = _artifact_path(path)
            _job_metadata(None, job_id, job)
            content = PgMiningFileStore(repository.backend).read_file(
                job_id, "/".join(parts[2:]), maximum=MAX_ARTIFACT_BYTES)
            return _payload(parts, kind, content)
        try:
            return await asyncio.to_thread(read)
        except (KeyError, ValueError, FileNotFoundError) as exc:
            raise translate(exc) from exc

    @routes.post(
        "/api/mining/artifacts/content", status_code=202,
        summary="保存挖掘产物修改",
        description="提交产物 path 与修改内容，返回保存操作的后台回执。",
    )
    async def save_artifact(request: Request):
        settings = await ctx.settings(request)
        body = await read_body(request, 3 * 1024 * 1024)
        try:
            job_id = artifact_job_id(body.get("path", ""))
        except ValueError as exc:
            raise translate(exc) from exc
        return await accept(request, services, "artifact.save", body, settings, job_id=job_id)

    @routes.get(
        "/api/mined-jobs/{identifier}",
        summary="查询 Skill 挖掘操作结果",
        description="用操作回执的 identifier 读取 status、result 和 error_code。",
    )
    async def operation_status(identifier: str, request: Request):
        await ctx.settings(request)
        async with services.tx.tenant_tx(ctx.tenant) as conn:
            task = await services.tasks.get(conn, task_id=identifier)
            if task is None or task["kind"] != "miner.skill_operation":
                raise HTTPException(404, "挖掘后台任务不存在")
            result = await State(services, ctx.tenant).get(conn, "result", identifier)
        return {"job_id": identifier, "status": task["status"], "result": result, "error_code": task["error_code"]}

    @routes.post(
        "/api/mined-jobs/{job_id}/skills/{skill_name}/submit", status_code=202,
        summary="将挖掘产物提交为 Skill 候选",
        description="用 job_id 和 skill_name 指定挖掘产物，提交后台操作；候选仍需审阅发布。",
    )
    async def submit_candidate(job_id: str, skill_name: str, request: Request):
        settings = await ctx.settings(request)
        body = await read_body(request)
        return await accept(request, services, "candidate.submit", {**body, "skill_name": skill_name},
                            settings, job_id=job_id)

    return routes
