"""Read the saved Skill Evolution Daily Report for the current tenant."""

from datetime import date, datetime, timedelta

from fastapi import APIRouter, Request
from starlette.exceptions import HTTPException

from team_skills.evolution.repository import EvolutionRepository
from team_skills.reports.snapshot import BEIJING, command_id
from teamEvolver.admin.authorization import require_tenant_admin
from teamEvolver.tenants.registry import current_tenant_id


def create_router(services):
    router = APIRouter(tags=["skill-evolution"])
    repo = EvolutionRepository(services.tx)

    @router.get(
        "/api/skill-evolution/daily-report",
        summary="查看指定日期的进化日报",
        description="按北京时间日期读取已保存的日报，默认昨天。若没有存档，则 report 为 null。",
    )
    async def daily_report(request: Request, day: date | None = None):
        require_tenant_admin(getattr(request.state, "console_user", None))
        today = datetime.now(BEIJING).date()
        day = day or today - timedelta(days=1)
        if not date(2000, 1, 1) <= day <= today:
            raise HTTPException(422, "Report date is outside the supported range")
        tenant_id = current_tenant_id()
        async with services.tx.tenant_tx(tenant_id) as conn:
            command = await repo.command(conn, command_id(day))
        report = command["result"] if command else None
        if report is not None:
            # Old archives can contain the retired replay summary.
            report = {key: value for key, value in report.items() if key != "summary"}
        return {"tenant_id": tenant_id, "day": day, "timezone": BEIJING.key, "report": report}

    return router
