"""Tenant admin review of cross-skill routing boundaries."""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from team_skills.api.candidates import actor, command_id, error
from team_skills.api.common import read_json
from team_skills.api.store_scope import selected_connection
from team_skills.candidates.repository import CandidateStateError
from team_skills.config import load_skills_config
from team_skills.evolution.consolidation import catalog, enqueue, select
from team_skills.evolution.repository import digest
from team_skills.library.repository import SkillLibraryError
from team_skills.library.store import snapshot
from teamEvolver.tenants.registry import current_tenant_id


def can_create_target(tx, connection_id):
    cloud = snapshot(tx)
    return not connection_id and not (cloud and cloud.connections)


def create_router(services):
    router = APIRouter(tags=["skill-evolution"])

    @router.get("/api/skill-consolidation", summary="读取可归并的 Skill 与候选",
                description="列出团队库或指定方舟 MA 连接的入口、候选修订、占用情况和目录指纹。")
    async def listing(request: Request):
        actor(request)
        connection_id = selected_connection(request)
        async with services.tx.tenant_tx(current_tenant_id()) as conn:
            rows = await catalog(conn, services.tx, connection_id)
        cloud = snapshot(services.tx)
        connections = [{"id": c["connection_id"], "name": c.get("config", {}).get("display_name")
                        or c["connection_id"]} for c in cloud.connections if c.get("enabled")] if cloud else []
        return {"entries": rows, "fingerprint": digest(rows), "connection_id": connection_id,
                "connections": connections, "can_create_target": can_create_target(services.tx, connection_id)}

    @router.post("/api/skill-consolidation", summary="生成可审阅的归并候选", status_code=202,
                 description="按已读取的目录指纹、保留入口、来源及归属理由受理后台任务；生成候选不会撤下线上入口。")
    async def stage(request: Request):
        who, tenant = actor(request), current_tenant_id()
        connection_id = selected_connection(request)
        body = await read_json(request)
        try:
            async with services.tx.tenant_tx(tenant) as conn:
                rows = await catalog(conn, services.tx, connection_id)
                if body.get("fingerprint") != digest(rows):
                    raise CandidateStateError("目录已变化，请刷新后重选")
                select(rows, body.get("target"), body.get("sources"),
                       can_create=can_create_target(services.tx, connection_id))
                reason = body.get("reason")
                if not isinstance(reason, str) or not reason.strip():
                    raise CandidateStateError("请说明归并理由")
                selection = {k: body[k] for k in ("target", "sources", "reason")}
                cfg = await load_skills_config(services.extras["config_repo"], conn)
                result = await enqueue(conn, services, tenant, cfg, command_id(request, "routing"),
                                       rows, selection, who, connection_id=connection_id)
        except SkillLibraryError as exc:
            raise error(exc) from exc
        return JSONResponse(status_code=202, content={"status": "accepted", "job_id": result["job_id"],
                            "status_url": "/api/jobs/" + result["job_id"]})

    return router
