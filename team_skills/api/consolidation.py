"""Tenant admin review of cross-skill routing boundaries."""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from team_skills.api.candidates import actor, command_id, error
from team_skills.api.common import read_json
from team_skills.candidates.repository import CandidateStateError
from team_skills.config import load_skills_config
from team_skills.evolution.consolidation import catalog, enqueue, select
from team_skills.evolution.repository import digest
from team_skills.library.repository import SkillLibraryError
from teamEvolver.tenants.registry import current_tenant_id


def create_router(services):
    router = APIRouter(tags=["skill-evolution"])

    @router.get("/api/skill-consolidation", summary="读取可归并的团队 Skill 与候选",
                description="列出当前租户的团队入口、线上版本、候选修订、占用情况与目录指纹。")
    async def listing(request: Request):
        actor(request)
        async with services.tx.tenant_tx(current_tenant_id()) as conn:
            rows = await catalog(conn, services.tx)
        return {"entries": rows, "fingerprint": digest(rows)}

    @router.post("/api/skill-consolidation", summary="生成可审阅的归并候选", status_code=202,
                 description="按已读取的目录指纹、保留入口、来源及归属理由受理后台任务；生成候选不会撤下线上入口。")
    async def stage(request: Request):
        who, tenant = actor(request), current_tenant_id()
        body = await read_json(request)
        try:
            async with services.tx.tenant_tx(tenant) as conn:
                rows = await catalog(conn, services.tx)
                if body.get("fingerprint") != digest(rows):
                    raise CandidateStateError("目录已变化，请刷新后重选")
                select(rows, body.get("target"), body.get("sources"))
                reason = body.get("reason")
                if not isinstance(reason, str) or not reason.strip():
                    raise CandidateStateError("请说明归并理由")
                selection = {k: body[k] for k in ("target", "sources", "reason")}
                cfg = await load_skills_config(services.extras["config_repo"], conn)
                result = await enqueue(conn, services, tenant, cfg, command_id(request, "routing"),
                                       rows, selection, who)
        except SkillLibraryError as exc:
            raise error(exc) from exc
        return JSONResponse(status_code=202, content={"status": "accepted", "job_id": result["job_id"],
                            "status_url": "/api/jobs/" + result["job_id"]})

    return router
