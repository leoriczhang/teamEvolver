"""Tenant-admin workbench statistics and paginated evidence."""

from datetime import date, datetime, time, timedelta
from typing import Literal

from fastapi import APIRouter, Query, Request
from starlette.exceptions import HTTPException

from ...admin.authorization import require_tenant_admin
from ...tenants.registry import current_tenant_id
from ..workbench import OUTPUT_KINDS, SESSION_METRICS, USAGE_KINDS, ZONE, WorkbenchQueries, overview


def install(router: APIRouter, tx):
    def window(request, start, end, selected=None):
        require_tenant_admin(getattr(request.state, "console_user", None))
        today = datetime.now(ZONE).date()
        end = end or today
        start = start or end - timedelta(days=6)
        if end > today or start > end or (end - start).days >= 366:
            raise HTTPException(400, "invalid workbench date range")
        if selected is not None and not start <= selected <= end:
            raise HTTPException(400, "detail date is outside the workbench range")
        return start, end

    def query(conn, start, end, connection):
        return WorkbenchQueries(
            conn, tx.pool.schema, current_tenant_id(), datetime.combine(start, time.min, ZONE),
            datetime.combine(end + timedelta(days=1), time.min, ZONE), connection,
        )

    @router.get(
        "/api/workbench/statistics",
        summary="查看团队工作台统计",
        description="start 和 end 是含端点的北京时间日期；传 connection 可仅统计一个 MA 连接。",
    )
    async def statistics(request: Request, start: date | None = None, end: date | None = None,
                         connection: str = Query("", max_length=200)):
        start, end = window(request, start, end)
        async with tx.tenant_tx(current_tenant_id()) as conn:
            return await overview(query(conn, start, end, connection), start, end)

    @router.get(
        "/api/workbench/statistics/details",
        summary="查看统计指标的明细",
        description="用 view 和 metric 指定指标，day 可选单日；返回明细列表及是否还有下一页。",
    )
    async def details(
        request: Request, view: Literal["sessions", "usage", "ranking", "outputs"], metric: str,
        start: date | None = None, end: date | None = None, day: date | None = None,
        connection: str = Query("", max_length=200), asset: str = Query("", max_length=1024),
        asset_connection: str = Query("", max_length=200), order: Literal["events", "sessions"] = "events",
        limit: int = Query(20, ge=1, le=50), offset: int = Query(0, ge=0),
    ):
        start, end = window(request, start, end, day)
        valid = {"sessions": SESSION_METRICS, "outputs": OUTPUT_KINDS, "usage": USAGE_KINDS, "ranking": USAGE_KINDS}
        if metric not in valid[view]:
            raise HTTPException(400, "unknown workbench metric")
        trend = []
        async with tx.tenant_tx(current_tenant_id()) as conn:
            repo = query(conn, start, end, connection)
            if view == "sessions":
                rows = await repo.session_details(metric, day, limit + 1, offset)
            elif view == "usage":
                rows = await repo.usage_details(metric, day, asset, asset_connection, limit + 1, offset)
                if asset and offset == 0:
                    trend = await repo.asset_trend(metric, asset, asset_connection)
            elif view == "ranking":
                rows = await repo.ranking(metric, day, order, limit + 1, offset)
            else:
                rows = await repo.output_details(metric, day, limit + 1, offset)
        return {"items": [dict(row) for row in rows[:limit]], "has_more": len(rows) > limit,
                "trend": [dict(row) for row in trend]}
