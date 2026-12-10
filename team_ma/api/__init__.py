"""MA console administration and tenant-key release snapshots."""

from __future__ import annotations

import hashlib
from uuid import uuid4

import httpx
from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException

from teamEvolver.admin.authorization import require_tenant_admin
from teamEvolver.managed_agents import MAError
from teamEvolver.prompts.ma.evolution import SYSTEM_PROMPT_TEMPLATE
from teamEvolver.security.agent_principal import resolve_agent_principal
from teamEvolver.tenants.registry import current_tenant_id

from ..bindings import accept_bindings
from ..commands import enqueue
from ..prompt_context import agent_prompt, client_for
from ..prompt_evolution import ACTIVE
from ..prompt_workspace import REVIEW_KIND, freeze_review, review_changes, valid_system
from ..replay_models import replay_models
from ..repository import MARepository
from ..schemas import BYOK_SECRET_PURPOSE, MAConflict, digest, public_config, unpack, validate_config


def _admin(request):
    require_tenant_admin(getattr(request.state, "console_user", None))


def _public(row):
    return {**{k: v for k, v in row.items() if k not in {"config", "target_fingerprint"}},
            "config": public_config(row["config"])}


def _operation_id(request, connection_id, kind):
    key = request.headers.get("idempotency-key", "")
    if len(key) > 200:
        raise HTTPException(400, "Idempotency-Key is too long")
    return "ma:" + hashlib.sha256(f"{connection_id}:{kind}:{key}".encode()).hexdigest()[:40] if key else None


async def _body(request):
    raw = await request.body()
    if len(raw) > 1024 * 1024:
        raise HTTPException(413, "MA configuration exceeds size limit")
    import json
    try:
        value = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(400, "Expected JSON object") from None
    if not isinstance(value, dict):
        raise HTTPException(400, "Expected JSON object")
    return value


def create_router(services=None, **kwargs):
    router = APIRouter(tags=["managed-agents"])
    if services is None or not services.extras.get("config_repo"):
        return router
    repo = MARepository(services.tx)

    async def require(conn, ident):
        row = await repo.connection(conn, ident)
        if not row:
            raise HTTPException(404, "MA connection not found")
        return row

    async def credentials(conn, body, previous):
        config = dict(body)
        secrets = services.extras.get("secret_repo")
        for key, ref in (("ma_api_key", "ma_secret_ref"), ("tenant_token", "tenant_token_ref")):
            value = config.pop(key, "")
            if value:
                if not isinstance(value, str) or len(value) > 8192:
                    raise HTTPException(400, "Invalid credential")
                if ref == "tenant_token_ref" and not value.startswith("tevt_"):
                    raise HTTPException(400, "A tenant data-plane Key (tevt_) is required")
                if not secrets:
                    raise HTTPException(503, "Credential encryption is not configured")
                config[ref] = (await secrets.store(conn, tenant_id=current_tenant_id(),
                                                   plaintext=value, purpose="managed-agents")).ref
            elif previous and ref in previous:
                config[ref] = previous[ref]
            if config.get(ref):
                if not secrets or not await secrets.describe(conn, secret_ref=config[ref]):
                    raise HTTPException(400, "Credential reference does not belong to this tenant")
        return config

    @router.get(
        "/api/ma/connections",
        summary="列出 MA 连接",
        description="返回当前租户的 connections。下一页把 next_after 作为 after 传入；后续操作使用 connection_id。",
    )
    async def list_connections(after: str = "", limit: int = 50):
        async with services.tx.tenant_tx(current_tenant_id()) as conn:
            rows = await repo.connections(conn, after=after, limit=limit)
        return {"connections": [_public(r) for r in rows],
                "next_after": rows[-1]["connection_id"] if len(rows) == min(limit, 100) else None}

    @router.get(
        "/api/ma/skill-jobs/{job_id}",
        summary="核对 MA Skill 写入结果",
        description="用发布或修改操作返回的 job_id 查询 status、result 和错误信息，确认云端写入是否成功。",
    )
    async def skill_job(job_id: str):
        async with services.tx.tenant_tx(current_tenant_id()) as conn:
            operation = await repo.operation(conn, job_id)
            task = await services.tasks.get(conn, task_id=job_id)
            if not operation or operation["kind"] != "ma.skill" or not task:
                raise HTTPException(404, "Cloud Skill job not found")
            connection = await repo.connection(conn, operation["connection_id"])
        failure = ((connection or {}).get("detail", {}).get("operation_errors", {}).get("ma.skill") or {})
        return {"status": task["status"], "result": operation["result"],
                "error": failure.get("error") if failure.get("job_id") == job_id else task.get("error_code", "")}

    @router.get(
        "/api/ma/connections/{connection_id}",
        summary="查看 MA 连接和采集进度",
        description="按 connection_id 查询配置、revision 和 sessions 游标；修改前先读取当前版本。",
    )
    async def get_connection(connection_id: str):
        async with services.tx.tenant_tx(current_tenant_id()) as conn:
            row = await require(conn, connection_id)
            cursors = await repo.cursors(conn, connection_id, limit=20)
        return {**_public(row), "sessions": cursors}

    async def model_options(ident):
        tenant = current_tenant_id()
        async with services.tx.tenant_tx(tenant) as conn:
            connection = await require(conn, ident)
        try:
            return await replay_models(services, tenant, connection)
        except (MAError, httpx.HTTPError, ValueError):
            raise HTTPException(502, "无法读取模型清单，请核对 MA Key 的目录权限和平台网络。") from None

    @router.get(
        "/api/ma/connections/{connection_id}/replay-models",
        summary="列出可选的回放入口模型",
        description="从 models 中选择模型 ID，再通过更新连接接口保存 replay_model_id。",
    )
    async def get_models(connection_id: str, request: Request, response: Response):
        _admin(request)
        response.headers["Cache-Control"] = "no-store"
        return {"models": await model_options(connection_id)}

    async def save(request, ident=None):
        _admin(request)
        body = await _body(request)
        expected = body.pop("expected_revision", 0)
        if type(expected) is not int or expected < 0:
            raise HTTPException(400, "expected_revision must be a nonnegative integer")
        if body.get("replay_model_id"):
            if not ident or set(body) != {"replay_model_id"}:
                raise HTTPException(400, "请先保存 MA 连接，再单独选择回放模型。")
            if body["replay_model_id"] not in await model_options(ident):
                raise HTTPException(400, "该模型不在当前连接的回放模型清单中。")
        actor = str((getattr(request.state, "console_user", None) or {}).get("id", ""))
        connection_id = ident or body.pop("connection_id", None) or "ma_" + uuid4().hex
        import re
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", connection_id):
            raise HTTPException(400, "Invalid connection ID")
        creation_hash = digest(body)
        operation_id = _operation_id(request, connection_id, "discover") if not ident else None
        try:
            async with services.tx.tenant_tx(current_tenant_id()) as conn:
                if operation_id:
                    existing = await repo.operation(conn, operation_id)
                    if existing:
                        if existing["input"].get("request", {}).get("creation_hash") != creation_hash:
                            raise MAConflict("Idempotency-Key was reused with different connection settings")
                        row = await repo.connection(conn, connection_id, existing["input"]["revision"])
                        job = await enqueue(conn, services, tenant_id=current_tenant_id(),
                                            connection_id=connection_id, kind="ma.discover",
                                            body={"creation_hash": creation_hash}, operation_id=operation_id)
                        return JSONResponse(status_code=202, content=jsonable_encoder(
                            {**job, "connection": _public(row)}))
                previous = await require(conn, ident) if ident else None
                config = await credentials(conn, body, previous["config"] if previous else None)
                config = validate_config({**(previous["config"] if previous else {}), **config})
                for model_id, ref in config["replay_model_secret_refs"].items():
                    secrets = services.extras.get("secret_repo")
                    metadata = await secrets.describe(conn, secret_ref=ref) if secrets else None
                    if not metadata or metadata["purpose"] != f"{BYOK_SECRET_PURPOSE}:{model_id}":
                        raise HTTPException(400, "Invalid tenant replay model credential reference")
                row = await repo.save(conn, tenant_id=current_tenant_id(), connection_id=connection_id,
                                      config=config, expected_revision=expected, actor=actor)
                operational = {"display_name", "poll_interval_seconds", "sync_interval_seconds", "enabled",
                               "prompt_evolution_enabled", "replay_model_secret_refs", "replay_model_id"}
                rediscover = bool(previous and row["enabled"] and config["replay_enabled"] and
                                  (not previous["enabled"] or
                                   {k: v for k, v in config.items() if k not in operational} !=
                                   {k: v for k, v in previous["config"].items() if k not in operational}))
                if (previous and config["replay_enabled"] != previous["config"]["replay_enabled"]) or rediscover:
                    await repo.status(conn, connection_id, row["status"], {
                        **row["detail"],
                        "replay_resources": {"status": "preparing" if config["replay_enabled"] else "disabled"},
                        "replay_capability": {"supported": False,
                                              "reason": "回放资源准备中" if config["replay_enabled"] else "disabled"},
                    })
                    row = await repo.connection(conn, connection_id)
                if not previous or rediscover:
                    job = await enqueue(conn, services, tenant_id=current_tenant_id(), connection_id=connection_id,
                                        kind="ma.discover",
                                        body={"creation_hash": creation_hash}, operation_id=operation_id)
                else:
                    return _public(row)
        except MAConflict as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return JSONResponse(status_code=202, content=jsonable_encoder({**job, "connection": _public(row)}))

    @router.post(
        "/api/ma/connections",
        summary="接入 MA 并开始发现资源",
        description=(
            "先完成租户分析模型测试，再提交 display_name、entry_agent_id、ma_api_key 和 tenant_token 等连接信息。"
            "保留 connection_id 跟踪发现任务。"
        ),
    )
    async def create_connection(request: Request):
        return await save(request)

    @router.put(
        "/api/ma/connections/{connection_id}",
        summary="更新 MA 连接",
        description="提交刚读到的 expected_revision 和需要修改的设置。若返回 202，请等待重新发现完成再核对资源。",
    )
    async def update_connection(connection_id: str, request: Request):
        return await save(request, connection_id)

    async def operation(request, ident, kind):
        _admin(request)
        body = await _body(request)
        if kind == "ma.collect" and set(body) - {"session_ids", "from_timestamp", "to_timestamp"}:
            raise HTTPException(400, "Expected session_ids or time range")
        if kind == "ma.prompt":
            if set(body) - {"mode"} or body.get("mode", "evolve") not in ("evolve", "normalize"):
                raise HTTPException(400, "Expected mode evolve or normalize")
        elif kind != "ma.collect" and body:
            raise HTTPException(400, "This operation takes no fields")
        if "session_ids" in body and (not isinstance(body["session_ids"], list)
                                     or not 1 <= len(body["session_ids"]) <= 100
                                     or any(not isinstance(v, str) or not v for v in body["session_ids"])):
            raise HTTPException(400, "session_ids must contain 1–100 IDs")
        for field in ("from_timestamp", "to_timestamp"):
            if field in body:
                from datetime import datetime
                try:
                    if not isinstance(body[field], str) or datetime.fromisoformat(body[field]).tzinfo is None:
                        raise ValueError()
                except ValueError:
                    raise HTTPException(400, "Expected timezone-aware ISO timestamp") from None
        async with services.tx.tenant_tx(current_tenant_id()) as conn:
            connection = await require(conn, ident)
            if kind == "ma.prompt" and not connection["enabled"]:
                raise HTTPException(409, "MA connection is paused")
            try:
                result = await enqueue(conn, services, tenant_id=current_tenant_id(), connection_id=ident, kind=kind,
                                       body=body, operation_id=_operation_id(request, ident, kind))
            except (MAConflict, ValueError) as exc:
                raise HTTPException(409, str(exc)) from None
        return JSONResponse(status_code=202, content=result)

    @router.post(
        "/api/ma/connections/{connection_id}/discover",
        summary="重新发现 MA 成员和 Skill",
        description="按 connection_id 提交发现任务，完成后通过 resources 接口检查云端版本及成员绑定。",
    )
    async def discover(connection_id: str, request: Request):
        return await operation(request, connection_id, "ma.discover")

    @router.post(
        "/api/ma/connections/{connection_id}/collect",
        summary="补采 MA 历史会话",
        description=(
            "session_ids 使用 MA 原生会话 ID，也可按带时区的 from_timestamp 和 to_timestamp 选范围。"
            "完成后到 TE 会话列表核对归档。"
        ),
    )
    async def collect(connection_id: str, request: Request):
        return await operation(request, connection_id, "ma.collect")

    @router.post(
        "/api/ma/connections/{connection_id}/reconcile",
        summary="核对 MA 云端资源状态",
        description="提交对账任务，比较该连接与云端的资源状态；通过任务回执查看执行结果。",
    )
    async def reconcile(connection_id: str, request: Request):
        return await operation(request, connection_id, "ma.reconcile")

    @router.post(
        "/api/ma/connections/{connection_id}/prompt-evolution",
        summary="生成 System Prompt 修改建议",
        description="mode=evolve 根据会话寻找职责缺口；normalize 整理现有正文。此操作生成建议，不会发布。",
    )
    async def evolve_prompt(connection_id: str, request: Request):
        return await operation(request, connection_id, "ma.prompt")

    @router.get(
        "/api/ma/connections/{connection_id}/prompt-evolution",
        summary="查看 System Prompt 建议记录",
        description="列出指定连接的生成记录和结果；审阅同一基线上的合并改动请打开 workspace。",
    )
    async def prompt_candidates(connection_id: str, request: Request):
        _admin(request)
        async with services.tx.tenant_tx(current_tenant_id()) as conn:
            await require(conn, connection_id)
            rows = await conn.fetch(
                "SELECT o.operation_id AS job_id,o.created_at,o.result,t.status AS job_status,t.error_code,"
                "coalesce(o.input->'request'->>'mode','evolve') AS mode,"
                "p.operation_id AS publish_job_id,p.result AS publication,pt.status AS publish_status,"
                "pt.error_code AS publish_error "
                f"FROM {repo.schema}.ma_operations o JOIN {repo.schema}.worker_tasks t "
                "ON t.tenant_id=o.tenant_id AND t.task_id=o.operation_id "
                f"LEFT JOIN {repo.schema}.ma_operations p ON p.tenant_id=o.tenant_id "
                "AND p.connection_id=o.connection_id AND p.kind='ma.prompt_publish' "
                "AND p.input->'request'->>'candidate_id'=o.operation_id "
                f"LEFT JOIN {repo.schema}.worker_tasks pt ON pt.tenant_id=p.tenant_id AND pt.task_id=p.operation_id "
                "WHERE o.connection_id=$1 AND o.kind='ma.prompt' "
                "ORDER BY o.created_at DESC,o.operation_id DESC LIMIT 20", connection_id,
            )
        return {"normalization_template": SYSTEM_PROMPT_TEMPLATE,
                "runs": [{**dict(row), "result": unpack(row["result"]),
                          "publication": unpack(row["publication"])} for row in rows]}

    async def live_prompt(tenant, connection_id):
        async with services.tx.tenant_tx(tenant) as conn:
            connection = await require(conn, connection_id)
        agent_id = connection["config"]["entry_agent_id"]
        try:
            async with client_for(services, tenant, connection) as client:
                base = agent_prompt(agent_id, await client.request("GET", f"agents/{agent_id}"))
        except MAError:
            raise HTTPException(502, "暂时无法读取 MA 的 System Prompt。") from None
        if base is None:
            raise HTTPException(409, "当前入口 Agent 没有可读取的 System Prompt。")
        return connection, base

    @router.get(
        "/api/ma/connections/{connection_id}/prompt-evolution/workspace",
        summary="审阅待发布的 System Prompt",
        description="返回实时 baseline、按段落分组的修改建议及 publications，供选择改动并预览最终正文。",
    )
    async def prompt_workspace(connection_id: str, request: Request, response: Response):
        _admin(request)
        response.headers["Cache-Control"] = "no-store"
        tenant = current_tenant_id()
        _, base = await live_prompt(tenant, connection_id)
        async with services.tx.tenant_tx(tenant) as conn:
            proposals = await repo.prompt_base_proposals(conn, connection_id, base)
            generations = await repo.prompt_activity(conn, connection_id, "ma.prompt", limit=1)
            publications = await repo.prompt_activity(conn, connection_id, "ma.prompt_publish", limit=10)
        generation = generations[0] if generations else None
        if generation:
            result = generation["result"] or {}
            generation.update(result={k: result[k] for k in ("status", "summary") if k in result})
        return {"baseline": base, "groups": review_changes(base, proposals), "generation": generation,
                "publications": publications, "normalization_template": SYSTEM_PROMPT_TEMPLATE}

    @router.post(
        "/api/ma/connections/{connection_id}/prompt-evolution/publish",
        summary="发布已审阅的 System Prompt",
        description=(
            "提交 base_version、base_sha256、selected_changes、manual_system 和 reviewed_system。按回执等待完成，"
            "再从工作区核对发布记录。"
        ),
    )
    async def publish_prompt_workspace(connection_id: str, request: Request):
        _admin(request)
        body = await _body(request)
        expected, selected, manual, reviewed = (
            body.get(k) for k in ("base_sha256", "selected_changes", "manual_system", "reviewed_system")
        )
        version = body.get("base_version")
        if (set(body) != {"base_version", "base_sha256", "selected_changes", "manual_system", "reviewed_system"}
                or not isinstance(version, str) or not version.isdecimal()
                or not isinstance(expected, str) or len(expected) != 64
                or not isinstance(selected, list) or len(selected) > 400
                or any(not isinstance(key, str) or len(key) != 64 for key in selected)
                or len(set(selected)) != len(selected)
                or not valid_system(reviewed) or (manual is not None and not valid_system(manual))):
            raise HTTPException(400, "提交内容无效，请检查选中的改动和待发布正文。")
        tenant = current_tenant_id()
        connection, base = await live_prompt(tenant, connection_id)
        if not connection["enabled"] or (base["version"], base["sha256"]) != (version, expected):
            raise HTTPException(409, "线上基线已变化或连接已暂停，请刷新后再审阅。")
        async with services.tx.tenant_tx(tenant) as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1,0))",
                               f"{tenant}:ma-prompt-review:{connection_id}")
            current = await require(conn, connection_id)
            if current["revision"] != connection["revision"]:
                raise HTTPException(409, "入口 Agent 的连接配置已变化，请重新审阅。")
            proposals = await repo.prompt_base_proposals(conn, connection_id, base)
            try:
                package = freeze_review(base, review_changes(base, proposals), selected, manual, reviewed)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from None
            candidate_id = "ma:prompt-review:" + digest([
                connection_id, base["id"], version, expected, package["candidate_sha256"],
                sorted(selected), package["content_source"],
            ])[:40]
            publish_id = "ma:prompt-publish:" + digest([connection_id, candidate_id])[:40]
            existing = await repo.operation(conn, publish_id)
            if not existing:
                activity = await repo.prompt_activity(conn, connection_id, "ma.prompt_publish", limit=1)
                if activity and activity[0]["status"] in ACTIVE:
                    raise HTTPException(409, "已有 System Prompt 发布任务正在处理，请等待回读。")
                _, created = await repo.accept(
                    conn, tenant_id=tenant, connection_id=connection_id, operation_id=candidate_id,
                    kind=REVIEW_KIND, payload={"agent_id": base["id"], "base_sha256": expected,
                                                "base_version": version, "review_sha256": package["candidate_sha256"]},
                )
                if created:
                    await repo.checkpoint(conn, candidate_id, {}, package)
            publisher = str((getattr(request.state, "console_user", None) or {}).get("id") or "service-root")
            pending = (existing["input"]["request"] if existing else
                       {"candidate_id": candidate_id, "candidate_sha256": package["candidate_sha256"],
                        "publisher": publisher})
            receipt = await enqueue(conn, services, tenant_id=tenant, connection_id=connection_id,
                                    kind="ma.prompt_publish", body=pending, operation_id=publish_id)
        return JSONResponse(status_code=202, content=receipt)

    @router.post(
        "/api/ma/connections/{connection_id}/prompt-evolution/{candidate_id}/publish",
        summary="发布单个 Prompt 候选",
        description="传入已审阅的 candidate_sha256；候选内容已变化时返回 409。受理后查询后台任务结果。",
    )
    async def publish_prompt(connection_id: str, candidate_id: str, request: Request):
        _admin(request)
        body = await _body(request)
        reviewed = body.get("candidate_sha256")
        if set(body) != {"candidate_sha256"} or not isinstance(reviewed, str) or len(reviewed) != 64:
            raise HTTPException(400, "Expected the reviewed candidate_sha256")
        tenant = current_tenant_id()
        operation_id = "ma:prompt-publish:" + digest([connection_id, candidate_id])[:40]
        async with services.tx.tenant_tx(tenant) as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1,0))",
                               f"{tenant}:ma-prompt-publish:{operation_id}")
            connection = await require(conn, connection_id)
            source = await repo.operation(conn, candidate_id)
            if not source or source["connection_id"] != connection_id or source["kind"] != "ma.prompt":
                raise HTTPException(404, "System Prompt candidate not found")
            candidate = source["result"] or {}
            if (not connection["enabled"] or candidate.get("agent_id") != connection["config"]["entry_agent_id"]
                    or candidate.get("status") != "candidate" or candidate.get("candidate_sha256") != reviewed
                    or not candidate.get("edits")):
                raise HTTPException(409, "Prompt candidate changed or cannot be published; regenerate and review")
            existing = await repo.operation(conn, operation_id)
            publisher = str((getattr(request.state, "console_user", None) or {}).get("id") or "service-root")
            payload = (existing["input"]["request"] if existing else
                       {"candidate_id": candidate_id, "candidate_sha256": reviewed, "publisher": publisher})
            result = await enqueue(conn, services, tenant_id=tenant, connection_id=connection_id,
                                   kind="ma.prompt_publish", body=payload, operation_id=operation_id)
        return JSONResponse(status_code=202, content=result)

    @router.get(
        "/api/ma/connections/{connection_id}/resources",
        summary="查看 MA 成员和 Skill 绑定版本",
        description=(
            "kind=agent 查成员，kind=skill 查 Skill。比较 record.latest_version 与 bound_versions，"
            "区分云端最新版和实际绑定版。"
        ),
    )
    async def resources(connection_id: str, after: str = "", limit: int = 100, kind: str = "skill"):
        if kind not in {"agent", "skill"}:
            raise HTTPException(400, "Expected agent or skill")
        async with services.tx.tenant_tx(current_tenant_id()) as conn:
            await require(conn, connection_id)
            rows = await repo.resources(conn, connection_id, after=after, limit=limit, kind=kind)
        keys = {"id", "name", "version", "source_version", "tree_sha256", "agents", "status", "drift",
                "latest_version", "bound_version", "bound_versions", "skill_backend", "desired_agents", "deleted"}
        return {"resources": [{**row, "record": {k: v for k, v in row["record"].items() if k in keys}}
                              for row in rows],
                "next_after": rows[-1]["logical_name"] if len(rows) == min(max(limit, 1), 100) else None}

    @router.put(
        "/api/ma/connections/{connection_id}/resources/{skill_name}/bindings",
        summary="更新 Skill 的成员挂载",
        description="expected_revision 来自资源记录；agent_ids 是完整目标名单。返回 202 时等待任务完成，再回读绑定。",
    )
    async def bindings(connection_id: str, skill_name: str, request: Request):
        _admin(request)
        body = await _body(request)
        if (set(body) != {"expected_revision", "agent_ids"} or not isinstance(body["agent_ids"], list)
                or type(body["expected_revision"]) is not int or body["expected_revision"] < 0
                or len(body["agent_ids"]) > 20
                or any(not isinstance(v, str) or not v for v in body["agent_ids"])
                or len(set(body["agent_ids"])) != len(body["agent_ids"])):
            raise HTTPException(400, "Expected expected_revision and agent_ids")
        async with services.tx.tenant_tx(current_tenant_id()) as conn:
            await require(conn, connection_id)
            try:
                result = await accept_bindings(
                    conn, services, tenant_id=current_tenant_id(), connection_id=connection_id, name=skill_name,
                    body=body, operation_id=_operation_id(request, connection_id, "bind:" + skill_name)
                    or "ma:" + uuid4().hex,
                    actor=(getattr(request.state, "console_user", None) or {}).get("id", "admin"),
                )
            except MAConflict as exc:
                raise HTTPException(409, str(exc)) from None
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
        return JSONResponse(status_code=202 if result.get("accepted") else 200, content=jsonable_encoder(result))

    @router.get(
        "/api/ma/connections/{connection_id}/releases",
        summary="查看 MA 发布历史",
        description="按 connection_id 查询发布记录，可用 limit 限制数量；核对发布版本、资源与漂移信息。",
    )
    async def releases(connection_id: str, limit: int = 50):
        async with services.tx.tenant_tx(current_tenant_id()) as conn:
            await require(conn, connection_id)
            rows = await repo.releases(conn, connection_id, limit=limit)
        # Config snapshots can contain scripts; only release/public version facts are returned.
        return {"releases": [{**{k: v for k, v in r.items() if k != "record"},
                              "record": _release_public(r["record"])} for r in rows]}

    @router.get(
        "/sync/ma/{connection_id}",
        summary="拉取已生效的 MA 发布清单",
        description="返回最近一次完整生效的发布；支持 If-None-Match，未变返回 304，尚无可用发布返回 503。",
    )
    async def sync_release(connection_id: str, request: Request, user_id: str = ""):
        principal = resolve_agent_principal(request, services.extras.get("config"), user_id)
        async with services.tx.tenant_tx(principal.tenant_id) as conn:
            await require(conn, connection_id)
            release = await repo.applied(conn, connection_id)
        if not release:
            raise HTTPException(503, "No fully applied MA release is available")
        etag = '"' + release["release_id"] + '"'
        headers = {"ETag": etag, "Cache-Control": "private, no-cache", "Vary": "Authorization"}
        validators = {v.strip().removeprefix("W/") for v in request.headers.get("if-none-match", "").split(",")}
        if etag in validators:
            return Response(status_code=304, headers=headers)
        return JSONResponse(content=jsonable_encoder(_release_public(release["record"])), headers=headers)

    return router


def _release_public(record):
    keys = ("release_id", "manifest_hash", "entry_agent_id", "entry_agent_version", "environment_id",
            "environment_hash", "agents", "skills", "connection_revision", "runtime_tree_sha256", "error", "drift")
    result = {k: record[k] for k in keys if k in record}
    environment = record.get("environment") or {}
    base = record.get("base_environment") or {}
    alias = record.get("environment_alias") or base.get("name")
    if not alias and environment.get("name") and not environment["name"].startswith("te-release-"):
        alias = environment["name"]
    if alias:
        result["environment_alias"] = alias
    if environment.get("name"):
        result["environment_name"] = environment["name"]
    return result
