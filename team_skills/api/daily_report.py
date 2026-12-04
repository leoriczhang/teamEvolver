"""Tenant console endpoint for the Skill Evolution Daily Report."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Request
from starlette.exceptions import HTTPException

from team_skills.evolution.daily_report import DailyReportQueries
from teamEvolver.admin.authorization import require_tenant_admin
from teamEvolver.tenants.registry import current_tenant_id

BEIJING = ZoneInfo("Asia/Shanghai")


def create_router(services):
    router = APIRouter(tags=["skill-evolution"])
    queries = DailyReportQueries(services.tx)

    @router.get("/api/skill-evolution/daily-report")
    async def daily_report(
        request: Request, day: date | None = None,
        section: Literal["changes", "outcomes"] = "changes",
        limit: int = Query(20, ge=1, le=50), offset: int = Query(0, ge=0),
    ):
        require_tenant_admin(getattr(request.state, "console_user", None))
        today = datetime.now(BEIJING).date()
        report_day = day or today - timedelta(days=1)
        if not date(2000, 1, 1) <= report_day <= today:
            raise HTTPException(422, "Report date is outside the supported range")
        start = datetime.combine(report_day, time.min, BEIJING)
        end = start + timedelta(days=1)
        tenant_id = current_tenant_id()
        async with services.tx.tenant_tx(tenant_id) as conn:
            data = await queries.read(
                conn, tenant_id=tenant_id, start=start, end=end, section=section, limit=limit, offset=offset,
            )
        return {"tenant_id": tenant_id, "day": report_day, "timezone": BEIJING.key, **data}

    return router
