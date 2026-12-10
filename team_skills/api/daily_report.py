"""Tenant console endpoint for the Skill Evolution Daily Report."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Query, Request
from starlette.exceptions import HTTPException

from team_replay.datasets.repository import DatasetError, safe_id
from team_replay.history import daily_replays
from team_skills.api.candidates import accepted
from team_skills.commands import enqueue_command
from team_skills.evolution.repository import digest
from team_skills.reports.queries import DailyReportQueries
from team_skills.reports.summary import BRIEF_SCHEMA_VERSION, REPLAY_SCHEMA_VERSION
from teamEvolver.admin.authorization import require_tenant_admin
from teamEvolver.config_runtime import TenantConfigMissing
from teamEvolver.tenants.registry import current_tenant_id

BEIJING = ZoneInfo("Asia/Shanghai")


def report_window(day):
    today = datetime.now(BEIJING).date()
    report_day = day or today - timedelta(days=1)
    if not date(2000, 1, 1) <= report_day <= today:
        raise HTTPException(422, "Report date is outside the supported range")
    start = datetime.combine(report_day, time.min, BEIJING)
    return report_day, start, start + timedelta(days=1)


def create_router(services):
    router = APIRouter(tags=["skill-evolution"])
    queries = DailyReportQueries(services.tx)

    @router.get(
        "/api/skill-evolution/daily-report",
        summary="查看指定日期的进化日报",
        description="day 使用北京时间日期，按 section 读取变更、产出、摘要或回放，可分页。",
    )
    async def daily_report(
        request: Request, day: date | None = None,
        section: Literal["changes", "outcomes", "brief", "replays"] = "changes",
        limit: int = Query(20, ge=1, le=50), offset: int = Query(0, ge=0),
    ):
        require_tenant_admin(getattr(request.state, "console_user", None))
        report_day, start, end = report_window(day)
        tenant_id = current_tenant_id()
        async with services.tx.tenant_tx(tenant_id) as conn:
            if section == "replays":
                data = await daily_replays(conn, services, start=start - timedelta(days=1), end=end,
                                          limit=min(limit, 10), offset=offset)
            else:
                data = await queries.read(
                    conn, tenant_id=tenant_id, start=start, end=end, section=section, limit=limit, offset=offset,
                )
        return {"tenant_id": tenant_id, "day": report_day, "timezone": BEIJING.key, **data}

    @router.post(
        "/api/skill-evolution/daily-report/summary", status_code=202,
        summary="生成日报中的回放摘要",
        description="在查询参数传 day，请求体传选中的 run_ids 数组，返回后台摘要任务回执。",
    )
    async def replay_summary(request: Request, day: date, run_ids: list[str] = Body(min_length=1, max_length=1000)):
        require_tenant_admin(getattr(request.state, "console_user", None))
        _, start, end = report_window(day)
        try:
            run_ids = sorted({safe_id(value) for value in run_ids})
        except DatasetError as error:
            raise HTTPException(422, "Invalid replay ID") from error
        tenant_id = current_tenant_id()
        async with services.tx.tenant_tx(tenant_id) as conn:
            try:
                config = await services.extras["config_repo"].read_tenant_module(conn, "skills")
            except TenantConfigMissing as error:
                raise HTTPException(503, "Skills model configuration is unavailable") from error
            info = {"version": REPLAY_SCHEMA_VERSION, "start": (start - timedelta(days=1)).isoformat(),
                    "end": end.isoformat(), "run_ids": run_ids, "config_revision": config.revision}
            command, _ = await enqueue_command(
                conn, services, tenant_id=tenant_id,
                command_id="daily-report:" + digest([tenant_id, info]),
                kind="skill.evolve", worker_kind="skill.daily_report", request=info,
                payload={**info, "operation": "daily_replay_summary", "model": config.config.get("model") or {}},
            )
        return accepted(command)

    @router.post(
        "/api/skill-evolution/daily-report/brief-summary", status_code=202,
        summary="生成当日候选变更摘要",
        description="在查询参数传 day，请求体传日报中的 event_keys 数组；等待后台任务生成摘要。",
    )
    async def brief_summary(request: Request, day: date, event_keys: list[str] = Body(min_length=1, max_length=10000)):
        require_tenant_admin(getattr(request.state, "console_user", None))
        _, start, end = report_window(day)
        try:
            event_keys = sorted(set(event_keys))
            for key in event_keys:
                candidate_id, _, seq = key.rpartition(":")
                safe_id(candidate_id)
                if not seq.isascii() or not seq.isdecimal() or seq.startswith("0") or len(seq) > 10:
                    raise DatasetError("invalid event sequence")
        except DatasetError as error:
            raise HTTPException(422, "Invalid revision event key") from error
        tenant_id = current_tenant_id()
        async with services.tx.tenant_tx(tenant_id) as conn:
            try:
                config = await services.extras["config_repo"].read_tenant_module(conn, "skills")
            except TenantConfigMissing as error:
                raise HTTPException(503, "Skills model configuration is unavailable") from error
            info = {"version": BRIEF_SCHEMA_VERSION, "start": start.isoformat(), "end": end.isoformat(),
                    "event_keys": event_keys, "config_revision": config.revision}
            command, _ = await enqueue_command(
                conn, services, tenant_id=tenant_id,
                command_id="daily-brief:" + digest([tenant_id, info]),
                kind="skill.evolve", worker_kind="skill.daily_report", request=info,
                payload={**info, "operation": "daily_change_brief", "model": config.config.get("model") or {}},
            )
        return accepted(command)

    return router
