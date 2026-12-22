"""Formal Session console queries from PostgreSQL and immutable payloads."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re

from fastapi import APIRouter, Query, Request
from starlette.exceptions import HTTPException

from teamEvolver.admin.authorization import require_tenant_admin
from teamEvolver.security.agent_principal import normalize_user_id
from teamEvolver.tenants.registry import current_tenant_id

from ..conversation_page import combine, conversation_page
from ..identifiers import tenant_user_session_id
from ..projections import session_list_meta, session_models, turn_models
from ..repository import SessionIngestionRepository
from ..skill_versions import session_skill_versions, snapshot_skill_ids
from ..stage_projection import STAGE_ORDER, stage_result
from . import _require_tenant_admin


def create_router(services):
    router = APIRouter(tags=["sessions"])
    tx = services.tx

    @router.get(
        "/api/session-intake/push-status",
        summary="核对外部会话的上报状态",
        description="用外部会话标识 external_id 和用户标识 user_id 查询对应的接入记录。",
    )
    async def push_status(request: Request, external_id: str, user_id: str,
                          batch_starts: str | None = Query(None, description="逗号分隔的候选起始批次 ID，最多 40 项。"),
                          source_id: str = Query("", description="原生会话指纹；对账时纳入其已知批次。"),
                          after_batch: str = Query("", description="上一页回执返回的 next_batch 游标。")):
        if getattr(request.state, "tenant_source", "") not in {"client", "token"}:
            require_tenant_admin(getattr(request.state, "console_user", None))
        tenant_id = current_tenant_id()
        try:
            normalized_user_id = normalize_user_id(user_id)
            tenant_user_session_id(tenant_id, normalized_user_id, external_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if (getattr(request.state, "tenant_source", "") == "client"
                and normalized_user_id != getattr(request.state, "agent_user_id", None)):
            raise HTTPException(403, "CLIENT_USER_MISMATCH")
        if batch_starts is not None:
            starts = batch_starts.split(",")
            if ((source_id and not re.fullmatch("[a-f0-9]{64}", source_id)) or len(after_batch) > 160 or
                    not 1 <= len(starts) <= 40 or starts[0] != external_id or
                    any(not re.fullmatch(r"te-client-[0-9a-f]{64}", s) for s in starts)):
                raise HTTPException(400, "invalid client batch range")
            async with tx.tenant_tx(tenant_id) as conn:
                rows = await conn.fetch(
                    f"SELECT ingestion_id,payload_ref,external_id,status FROM {tx.pool.schema}.ingestions "
                    "WHERE tenant_id=$1 AND user_id=$2 AND source='push' AND dedupe_key='push:'||external_id "
                    "AND ingestion_id>$5 AND (split_part(external_id,':',1)=ANY($3::text[]) "
                    "OR ($4<>'' AND (split_part(external_id,':',2)=$4 OR ingestion_id IN ("
                    f"SELECT split_part(ingestion_id,':split:',1) FROM {tx.pool.schema}.sessions WHERE "
                    "user_id=$2 AND source='push' AND meta->>'client_source_id'=$4)))) ORDER BY ingestion_id LIMIT 41",
                    tenant_id, normalized_user_id, starts, source_id, after_batch,
                )
                next_batch = rows[39]["ingestion_id"] if len(rows) > 40 else None
                rows = rows[:40]
                repo = SessionIngestionRepository(tx)
                grouped = [(r, await repo.push_status(conn, tenant_id=tenant_id, external_id=r["external_id"],
                                                      user_id=normalized_user_id)) for r in rows]
                archive_ids = [i["session_id"] for _, items in grouped for i in items if i["session_id"]]
                archived = {r["session_id"]: r["content_ref"] for r in await conn.fetch(
                    f"SELECT session_id,content_ref FROM {tx.pool.schema}.sessions "
                    "WHERE user_id=$1 AND session_id=ANY($2::text[])", normalized_user_id, archive_ids)}

            def evidence(doc):
                return [{"key": t.get("client_turn_id"), "signature": hashlib.sha256(json.dumps(
                    [t.get(k) for k in ("timestamp", "prompt_text", "response_text")],
                    ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()} for t in doc["turns"]]

            def read_coverage():
                result = []
                get = services.extras["session_payloads"].get_session
                for row, items in grouped:
                    original = get(row["payload_ref"])
                    result.append({"ingestion_id": row["ingestion_id"], "external_id": row["external_id"],
                                   "source": (original.get("runtime_context") or {}).get("client_source_id"),
                                   "status": row["status"],
                                   "received": evidence(original), "archived": [
                                       t for i in items if i["session_id"] in archived
                                       for t in evidence(get(archived[i["session_id"]]))]})
                return result
            return {"coverage": await asyncio.to_thread(read_coverage), "next_batch": next_batch}
        async with tx.tenant_tx(tenant_id) as conn:
            items = await SessionIngestionRepository(tx).push_status(
                conn, tenant_id=tenant_id, external_id=external_id, user_id=normalized_user_id,
            )
        if not items:
            raise HTTPException(404, "Session push not found")
        return {"items": items}

    async def listing(request, limit, offset, search="", decision="", skill="", start="", end="",
                      *, oldest_first=False, connection_id=None, readable_only=False, grouped=False):
        _require_tenant_admin(request)
        if not 1 <= limit <= 200 or offset < 0:
            raise HTTPException(400, "invalid Session page")
        where = (
            "WHERE ($1='' OR session_id ILIKE '%'||$1||'%' OR meta::text ILIKE '%'||$1||'%') "
            "AND ($2='' OR decision=$2) AND ($3='' OR meta::text ILIKE '%'||$3||'%') "
            "AND ($4::text='' OR business_time>=$4::timestamptz) "
            "AND ($5::text='' OR business_time<=$5::timestamptz) "
            "AND ($6::text IS NULL OR coalesce(meta->>'ma_connection_id','')=$6) "
            "AND (NOT $7::boolean OR (content_ref<>'' AND content_hash<>''))"
        )
        params = (search, decision, skill, start, end, connection_id, readable_only)
        direction = "ASC" if oldest_first else "DESC"
        if not grouped:
            where += " AND source<>'conversation'"
        async with tx.tenant_tx(current_tenant_id()) as conn:
            if grouped:
                rows, total = await conversation_page(conn, tx.pool.schema, where, params, direction, limit, offset)
            else:
                rows = await conn.fetch(
                    f"SELECT session_id,user_id,source,decision,judge,meta,content_ref,content_hash,"
                    f"business_time,ingested_at FROM {tx.pool.schema}.sessions {where} "
                    f"ORDER BY business_time {direction} NULLS LAST, session_id {direction} "
                    "LIMIT $8 OFFSET $9", *params, limit, offset)
                total = await conn.fetchval(f"SELECT count(*) FROM {tx.pool.schema}.sessions {where}", *params)

        semaphore = asyncio.Semaphore(8)
        name_reader = services.extras.get("ma_session_skill_names")
        pending_names = {}

        async def names_for(session, meta):
            runtime = session.get("runtime") or {}
            connection = runtime.get("connection_id") or meta.get("ma_connection_id")
            ids = snapshot_skill_ids(session)
            if not name_reader or not connection or not ids:
                return {}
            key = (connection, tuple(ids))
            if key not in pending_names:
                pending_names[key] = asyncio.create_task(
                    name_reader(current_tenant_id(), connection, ids))
            return await pending_names[key]

        async def present(row):
            item = dict(row)
            for key in ("gid", "matched", "total"):
                item.pop(key, None)
            for key in ("judge", "meta"):
                item[key] = json.loads(item[key]) if isinstance(item[key], str) else item[key]
            content_ref = item.get("content_ref", "")
            title = str(item["meta"].get("title") or "").strip()
            missing_title = not title and item["meta"].get("title_projection_empty") is not True
            if content_ref and (missing_title or item["meta"].get("skill_versions_revision") != 1
                                or "models" not in item["meta"]):
                try:
                    async with semaphore:
                        session = await asyncio.to_thread(services.extras["session_payloads"].get_session, content_ref)
                        names = await names_for(session, item["meta"])
                        meta = session_list_meta(session, item["meta"], skill_names=names)
                        async with tx.tenant_tx(current_tenant_id()) as conn:
                            await SessionIngestionRepository(tx).cache_list_meta(conn, row=item, meta=meta)
                    item["meta"] = meta
                    title = str(meta.get("title") or "").strip()
                except (FileNotFoundError, KeyError, TypeError, ValueError):
                    pass
            item.pop("content_ref", None)
            item.pop("content_hash", None)
            item.update(title=title or item["session_id"],
                        user_alias=item["meta"].get("user_display_name") or item["user_id"],
                        status="archived", timestamp=item["business_time"],
                        num_turns=item["meta"].get("num_turns"),
                        models=item["meta"].get("models") or [],
                        used_skills=item["meta"].get("used_skills") or [],
                        available_skills=item["meta"].get("available_skills"),
                        used_skill_versions=item["meta"].get("used_skill_versions") or [],
                        available_skill_versions=item["meta"].get("available_skill_versions") or [])
            return item

        values = await asyncio.gather(*(present(row) for row in rows))
        if grouped:
            values = combine(rows, values)
        return {"sessions": values, "total": total, "limit": limit, "offset": offset,
                "has_more": offset + len(values) < total}

    @router.get(
        "/api/sessions/page",
        summary="分页查找会话",
        description="按连接、Skill、分析结论、时间或关键词筛选；从列表取 session_id 继续查看正文或分析阶段。",
    )
    async def page(request: Request, limit: int = 20, offset: int = 0, search: str = "", decision: str = "",
                   skill: str = "", start: str = "", end: str = "", sort_by: str = "", order: str = "",
                   connection_id: str | None = None, readable_only: bool = False,
                   grouped: bool = Query(False, description="先按原会话分组再分页，保留可打开的归档批次。")):
        return await listing(request, limit, offset, search, decision, skill, start, end,
                             oldest_first=sort_by == "time" and order == "asc",
                             connection_id=connection_id, readable_only=readable_only, grouped=grouped)

    @router.get(
        "/api/sessions/analysis",
        summary="汇总会话分析结论",
        description="返回归档分析的总数和按决策分类的数量，用于查看分布。",
    )
    async def analysis(request: Request):
        _require_tenant_admin(request)
        async with tx.tenant_tx(current_tenant_id()) as conn:
            rows = await conn.fetch(f"SELECT decision,count(*) AS count FROM {tx.pool.schema}.sessions "
                                    "WHERE NOT (meta ? 'analysis_owner' OR meta ? 'analysis_pending') "
                                    "GROUP BY decision")
        return {"stats": {"total": sum(r["count"] for r in rows),
                          "decisions": {r["decision"]: r["count"] for r in rows}, "modes": {"model": sum(
                              r["count"] for r in rows)}}}

    @router.get(
        "/api/sessions/export",
        summary="导出筛选后的会话",
        description="用 ids 指定记录，或按 search 和 decision 筛选；format 选择 JSON 或 CSV。",
    )
    async def export(request: Request, format: str = "json", ids: str = "", search: str = "", decision: str = ""):
        import csv
        import io

        from fastapi.responses import Response
        if format not in {"json", "csv"}:
            raise HTTPException(400, "format must be json or csv")
        page = await listing(request, 200, 0, search, decision)
        rows = [r for r in page["sessions"] if not ids or r["session_id"] in ids.split(",")]
        for row in rows:
            for key in ("timestamp", "business_time", "ingested_at"):
                if hasattr(row.get(key), "isoformat"):
                    row[key] = row[key].isoformat()
        if format == "json":
            content = json.dumps(rows, ensure_ascii=False)
        else:
            stream = io.StringIO()
            writer = csv.DictWriter(stream, fieldnames=["session_id", "user_id", "decision",
                                                       "business_time", "ingested_at"], extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
            content = stream.getvalue()
        return Response(content, media_type="application/json" if format == "json" else "text/csv",
                        headers={"X-Export-Count": str(len(rows))})

    @router.get(
        "/api/sessions/{session_id}/content",
        summary="读取会话正文和 Skill 版本",
        description="用 TE 归档 ID 查询会话内容，并核对运行时实际使用的 Skill 版本。",
    )
    async def content(session_id: str, request: Request):
        _require_tenant_admin(request)
        async with tx.tenant_tx(current_tenant_id()) as conn:
            row = await conn.fetchrow(f"SELECT content_ref,user_id,meta,judge,decision,business_time,ingested_at "
                                      f"FROM {tx.pool.schema}.sessions WHERE session_id=$1", session_id)
        if row is None:
            raise HTTPException(404, "Session not found")
        session = await asyncio.to_thread(services.extras["session_payloads"].get_session, row["content_ref"])
        meta = json.loads(row["meta"]) if isinstance(row["meta"], str) else dict(row["meta"])
        turns = session.get("turns") if isinstance(session.get("turns"), list) else []
        runtime = session.get("runtime") if isinstance(session.get("runtime"), dict) else {}
        connection_id = runtime.get("connection_id") or meta.get("ma_connection_id")
        name_reader = services.extras.get("ma_session_skill_names")
        names = (await name_reader(current_tenant_id(), connection_id, snapshot_skill_ids(session))
                 if name_reader else {})
        return {
            **session, "user_id": row["user_id"],
            "turns": [{**t, "models": turn_models(t)} for t in turns if isinstance(t, dict)],
            "skill_versions": session_skill_versions(session, names, meta=meta),
            "user_alias": meta.get("user_display_name") or row["user_id"],
            "meta": meta, "judge": json.loads(row["judge"]),
            "turns_available": bool(turns), "turns_source": "archive" if turns else "",
            "summary": {
                "title": meta.get("title") or session.get("title") or session_id,
                "user_alias": meta.get("user_display_name") or row["user_id"] or session.get("user_alias"),
                "status": "archived", "num_turns": len(turns),
                "models": session_models(session),
            },
            "business_time": row["business_time"], "ingested_at": row["ingested_at"],
        }

    @router.get(
        "/api/sessions/{session_id}/stages",
        summary="查看会话各分析阶段",
        description="按执行顺序返回归档会话的阶段记录；用其中的阶段名继续查询单阶段详情。",
    )
    async def stages(session_id: str, request: Request):
        _require_tenant_admin(request)
        async with tx.tenant_tx(current_tenant_id()) as conn:
            row = await conn.fetchrow(f"SELECT ingestion_id FROM {tx.pool.schema}.sessions WHERE session_id=$1",
                                      session_id)
            if row is None:
                raise HTTPException(404, "Session not found")
            results = await conn.fetch(f"SELECT stage,status,created_at,updated_at,error_code "
                                       f"FROM {tx.pool.schema}.session_stage_results WHERE ingestion_id=$1",
                                       row["ingestion_id"])
        ranks = {name: index for index, name in enumerate(STAGE_ORDER)}
        return {"stages": sorted((dict(r) for r in results), key=lambda r: (
            ranks.get(r["stage"], len(ranks)), r["stage"]))}

    @router.get(
        "/api/sessions/{session_id}/stages/{stage}",
        summary="读取单个分析阶段的结果",
        description="传入归档 session_id 和阶段标识 stage，返回匹配的阶段记录。",
    )
    async def stage_detail(session_id: str, stage: str, request: Request):
        _require_tenant_admin(request)
        async with tx.tenant_tx(current_tenant_id()) as conn:
            row = await conn.fetchrow(f"SELECT ingestion_id,user_id FROM {tx.pool.schema}.sessions WHERE session_id=$1",
                                      session_id)
            if row is None:
                raise HTTPException(404, "Session not found")
            result = await conn.fetchrow(
                f"SELECT stage,status,detail,error_code,created_at,updated_at,result_ref "
                f"FROM {tx.pool.schema}.session_stage_results WHERE ingestion_id=$1 AND stage=$2",
                row["ingestion_id"], stage,
            )
        if result is None:
            raise HTTPException(404, "Session stage not found")
        item = dict(result)
        ref = item.pop("result_ref")
        item["detail"] = json.loads(item["detail"]) if isinstance(item["detail"], str) else item["detail"]
        item.update(result_available=False, result=None)
        if ref:
            try:
                session = await asyncio.to_thread(services.extras["session_payloads"].get_session, ref)
            except (FileNotFoundError, KeyError):
                item["result_unavailable_reason"] = "阶段产物暂不可读取"
            else:
                item.update(result_available=True, result=stage_result(stage, {**session, "user_id": row["user_id"]}))
                runtime = session.get("runtime")
                if isinstance(runtime, dict) and runtime.get("type") == "managed-agents":
                    item["connection_id"] = runtime.get("connection_id") or None
        else:
            item["result_unavailable_reason"] = "该阶段尚未保存产物"
        return item

    return router
