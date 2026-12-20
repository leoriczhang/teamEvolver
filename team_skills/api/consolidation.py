"""Tenant admin review of cross-skill routing boundaries."""
import json

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from team_skills.api.candidates import actor, command_id, error
from team_skills.api.common import read_json
from team_skills.api.store_scope import selected_connection
from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.config import load_skills_config
from team_skills.evolution.consolidation import catalog, enqueue, rebuild_inputs, rename_candidate, select
from team_skills.evolution.merge_dependencies import enqueue as enqueue_dependencies
from team_skills.evolution.repository import digest, lock_key
from team_skills.library.repository import SkillLibraryError
from team_skills.library.store import snapshot
from teamEvolver.tenants.registry import current_tenant_id


def can_create_target(tx, connection_id):
    cloud = snapshot(tx)
    return bool(connection_id) or not (cloud and cloud.connections)


async def jobs(conn, tx, *, offset=0, active=False):
    cols = ("c.command_id job_id,c.created_at,coalesce(k.detail#>>'{routing_merge,target}',"
            "c.payload#>>'{selection,target}') target,"
            "coalesce((SELECT jsonb_agg(src->'name') FROM jsonb_array_elements(k.detail#>'{routing_merge,sources}') "
            "src),c.payload#>'{selection,sources}') sources,c.payload->>'connection_id' connection_id,"
            "w.status worker_status,w.error_code,c.result->>'status' outcome,c.result->>'reason' reason,"
            "coalesce(k.candidate_id,c.result->>'candidate_id') candidate_id,k.status candidate_status,"
            "k.revision candidate_revision")
    pending = "AND w.status NOT IN ('succeeded','cancelled','failed')" if active else ""
    rows = await conn.fetch(
        f"SELECT {cols} FROM {tx.pool.schema}.skill_commands c JOIN {tx.pool.schema}.worker_tasks w "
        f"ON w.task_id=c.command_id LEFT JOIN LATERAL (SELECT * FROM {tx.pool.schema}.skill_candidates cand WHERE "
        "c.result->>'candidate_id' IS NOT NULL AND (cand.candidate_id=c.result->>'candidate_id' OR "
        "cand.detail#>>'{routing_merge,command_id}'=c.command_id) ORDER BY cand.created_at DESC LIMIT 1) k ON true "
        "WHERE c.payload->>'operation'='routing_consolidation' "
        f"AND c.payload#>>'{{selection,target}}' IS NOT NULL {pending} ORDER BY c.created_at DESC,c.command_id DESC "
        + ("" if active else "LIMIT 21 OFFSET $1"), *([] if active else [offset]))
    return [{**dict(r), "sources": json.loads(r["sources"]) if isinstance(r["sources"], str) else r["sources"]}
            for r in rows]


def create_router(services):
    router = APIRouter(tags=["skill-evolution"])

    @router.get("/api/skill-consolidation/jobs", summary="查看归并记录",
                description="从当前租户的持久化任务读取归并状态、结果及候选入口，可在离开页面后继续查看。")
    async def history(request: Request, offset: int = Query(0, ge=0, description="已跳过的归并记录数")):
        actor(request)
        async with services.tx.tenant_tx(current_tenant_id()) as conn:
            rows = await jobs(conn, services.tx, offset=offset)
        return {"jobs": rows[:20], "has_more": len(rows) > 20}

    @router.post("/api/skill-consolidation/rename", summary="更改待审归并候选名称",
                 description="保留当前归并正文，将旧候选留存为历史并以新名称创建候选；不写入方舟。")
    async def rename(request: Request):
        who, tenant = actor(request), current_tenant_id()
        body = await read_json(request)
        if not isinstance(body.get("target"), str) or type(body.get("revision")) is not int:
            raise CandidateStateError("请提供候选修订号和新名称")
        async with services.tx.tenant_tx(tenant) as conn:
            cfg = await load_skills_config(services.extras["config_repo"], conn)
            item = await rename_candidate(conn, services.tx, tenant, selected_connection(request),
                                          body.get("candidate_id"), body["revision"], body["target"].strip(),
                                          who, cfg.bundle_limits)
            await enqueue_dependencies(conn, services, tenant, cfg, item)
        return {"candidate_id": item["candidate_id"], "revision": item["revision"]}

    @router.post("/api/skill-consolidation/dependencies", status_code=202, summary="检查并修订归并调用方",
                 description="按已打开的主候选修订核对同范围内其余 Skill；将有证据的联动改动暂存为候选。")
    async def dependencies(request: Request):
        actor(request)
        tenant, body = current_tenant_id(), await read_json(request)
        async with services.tx.tenant_tx(tenant) as conn:
            item = await CandidateRepository(services.tx).require(conn, body.get("candidate_id"), for_update=True)
            plan = item["detail"].get("routing_merge") or {}
            if (not plan or item["status"] != "open" or item["revision"] != body.get("revision")
                    or plan.get("connection_id", "") != selected_connection(request)):
                raise CandidateStateError("请选择当前连接的待审归并修订")
            cfg = await load_skills_config(services.extras["config_repo"], conn)
            job = await enqueue_dependencies(conn, services, tenant, cfg, item, retry=command_id(request, "peers"))
        return {"status": "accepted", "job_id": job, "status_url": "/api/jobs/" + job}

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

    @router.post("/api/skill-consolidation/rebuild", status_code=202, summary="按原归并要求重新整合完整项目",
                 description="从指定待审修订和已冻结来源生成同一候选的下一版；完成前保留原稿，不改动部署。")
    async def rebuild(request: Request):
        who, tenant = actor(request), current_tenant_id()
        body, connection = await read_json(request), selected_connection(request)
        async with services.tx.tenant_tx(tenant) as conn:
            await lock_key(conn, tenant, f"routing-submission:{connection}")
            item = await CandidateRepository(services.tx).require(conn, body.get("candidate_id"))
            plan = item["detail"].get("routing_merge") or {}
            if not plan or item["status"] != "open" or item["revision"] != body.get("revision"):
                raise CandidateStateError("请选择当前待审归并修订")
            selection = {"target": item["skill_name"], "reason": plan["reason"],
                         "sources": [r["name"] for r in plan["sources"]],
                         "rebuild": {k: item[k] for k in ("candidate_id", "revision", "tree_sha256")}}
            if body.get("feedback"):
                selection["feedback"] = str(body["feedback"])
            rows = await rebuild_inputs(conn, services.tx, await catalog(conn, services.tx, connection),
                                        selection, connection)
            if any(j["target"] == item["skill_name"] and (j["connection_id"] or "") == connection
                   for j in await jobs(conn, services.tx, active=True)):
                raise CandidateStateError("该归并已有任务正在运行")
            cfg = await load_skills_config(services.extras["config_repo"], conn)
            result = await enqueue(conn, services, tenant, cfg, command_id(request, "routing"), rows, selection, who,
                                   connection_id=connection)
        return {"status": "accepted", "job_id": result["job_id"], "status_url": "/api/jobs/" + result["job_id"]}

    @router.post("/api/skill-consolidation", summary="生成可审阅的归并候选", status_code=202,
                 description="按已读取的目录指纹、保留入口、来源及归属理由受理后台任务；生成候选不会撤下线上入口。")
    async def stage(request: Request):
        who, tenant = actor(request), current_tenant_id()
        connection_id = selected_connection(request)
        body = await read_json(request)
        try:
            async with services.tx.tenant_tx(tenant) as conn:
                await lock_key(conn, tenant, f"routing-submission:{connection_id}")
                rows = await catalog(conn, services.tx, connection_id)
                if body.get("fingerprint") != digest(rows):
                    raise CandidateStateError("目录已变化，请刷新后重选")
                select(rows, body.get("target"), body.get("sources"),
                       can_create=can_create_target(services.tx, connection_id))
                names = {body["target"], *body["sources"]}
                for job in await jobs(conn, services.tx, active=True):
                    if (job["connection_id"] or "") == connection_id and names.intersection(
                        [job["target"], *job["sources"]]
                    ):
                        raise CandidateStateError(f"已有归并任务正在处理所选 Skill，请查看归并记录：{job['target']}")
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
