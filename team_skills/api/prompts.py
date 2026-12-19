"""PG Prompt Studio settings and queued stage tests."""

from __future__ import annotations

import asyncio
import copy
import re

from fastapi import APIRouter, Request
from starlette.exceptions import HTTPException

from session_ingestion.queries import SessionQueries
from teamEvolver.tenants.registry import current_tenant_id

from ..candidates.repository import CandidateRepository
from ..commands import enqueue_command
from ..evolution.repository import EvolutionRepository, digest, lock_key
from ..prompt_studio import blacklist
from ..prompt_studio import catalog as studio
from ..prompt_studio.context import prompt_context
from ..prompt_studio.versions import PromptVersions
from .candidates import accepted, actor, command_id
from .common import read_json


def create_router(services):
    router = APIRouter(tags=["prompt-studio"])
    tx, configs = services.tx, services.extras["config_repo"]
    versions = PromptVersions(tx)

    async def read():
        async with tx.tenant_tx(current_tenant_id()) as conn:
            return await configs.read_tenant_module(conn, "skills")

    async def show(stage_id=None, graph=False):
        if stage_id:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                row = await configs.read_tenant_module(conn, "skills")
                return {**studio.get_prompt(stage_id, row.config), "revision": row.revision,
                        **await versions.detail(conn, stage_id, row.config)}
        row = await read()
        with prompt_context(row.config):
            if graph:
                return studio.pipeline_graph()
            return studio.get_prompt(stage_id) if stage_id else {"prompts": studio.list_prompts()}

    @router.get(
        "/api/skill-evolution/pipeline",
        summary="查看进化流水线阶段图",
        description="返回各阶段及其关系，用于定位需要查看或调试的提示词阶段。",
    )
    async def pipeline():
        return await show(graph=True)

    @router.get(
        "/api/skill-evolution/prompts",
        summary="列出进化阶段提示词",
        description="查看提示词目录，选择 stage_id 读取阶段详情。",
    )
    async def prompts():
        return await show()

    @router.get(
        "/api/skill-evolution/prompts/{stage_id}",
        summary="读取指定阶段提示词",
        description="用 stage_id 查询阶段当前的提示词及其配置。",
    )
    async def detail(stage_id: str):
        try:
            return await show(stage_id)
        except KeyError as exc:
            raise HTTPException(404, "unknown Prompt stage") from exc

    async def update(stage_id, request, reset=False):
        actor(request)
        raw = await read_json(request)
        prompt_only = raw.pop("prompt_only", False) if reset else False
        if type(prompt_only) is not bool:
            raise HTTPException(400, "prompt_only must be boolean")
        if stage_id not in studio._STAGE_CATALOG:
            raise HTTPException(404, "unknown Prompt stage")
        if studio._STAGE_CATALOG[stage_id].get("text_only") and set(raw) - {
            "prompt", "use_version", "version_name", "expected_revision",
        }:
            raise HTTPException(400, "this stage supports Prompt text settings only")
        if set(raw) - {
            "prompt",
            "model",
            "base_url",
            "temperature",
            "max_tokens",
            "expected_revision",
            "clear_api_key",
            "api_key",
            "version_name",
            "use_version",
        }:
            raise HTTPException(400, "unsupported Prompt setting")
        name = raw.get("version_name")
        use = raw.get("use_version")
        if "expected_revision" in raw and (type(raw["expected_revision"]) is not int or raw["expected_revision"] < 1):
            raise HTTPException(400, "expected_revision must be a positive integer")
        if reset and set(raw) - {"expected_revision"}:
            raise HTTPException(400, "reset accepts only expected_revision and prompt_only")
        if "version_name" in raw and (not isinstance(name, str) or not name.strip() or len(name) > 100):
            raise HTTPException(400, "version_name must contain 1..100 characters")
        if "use_version" in raw and (type(use) is not int or use < 0 or "prompt" in raw or name or reset):
            raise HTTPException(400, "use_version requires a nonnegative version without edits")
        async with tx.tenant_tx(current_tenant_id()) as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", f"prompts:{current_tenant_id()}")
            row = await configs.read_tenant_module(conn, "skills")
            value = copy.deepcopy(row.config)
            settings = value.setdefault("stage_settings", {})
            if "prompt" in raw and (not isinstance(raw["prompt"], str) or not raw["prompt"].strip()):
                raise HTTPException(400, "prompt is empty")
            if stage_id == blacklist.STAGE and "prompt" in raw and (
                len(raw["prompt"]) > blacklist.MAX_PROMPT_CHARS or "\0" in raw["prompt"]
            ):
                raise HTTPException(400, "invalid evolution blacklist prompt")
            try:
                await versions.change(conn, current_tenant_id(), stage_id, value, studio._default_prompt(stage_id),
                                      body=raw.get("prompt"), use=0 if reset else use, name=name and name.strip())
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            if reset:
                if not prompt_only:
                    settings.pop(stage_id, None)
            else:
                if set(raw) & {"model", "base_url", "temperature", "max_tokens", "clear_api_key", "api_key"}:
                    settings.setdefault(stage_id, {}).update(
                        {k: raw[k] for k in ("model", "base_url", "temperature", "max_tokens") if k in raw})
                if raw.get("clear_api_key"):
                    settings[stage_id].pop("secret_ref", None)
                if raw.get("api_key"):
                    import os

                    from teamEvolver.security import SecretBox, SecretRepository
                    master = os.environ.get("TEAMEVOLVER_SECRET_MASTER_KEY") or os.environ.get(
                        "TEAMEVOLVER_ROOT_API_KEY")
                    if not master:
                        raise HTTPException(503, "configure secret master key before storing credentials")
                    ref = await SecretRepository(tx, SecretBox(master)).store(
                        conn, tenant_id=current_tenant_id(), plaintext=raw["api_key"], purpose="llm-stage")
                    settings[stage_id]["secret_ref"] = ref.ref
            revision = await configs.write_tenant_module(
                conn, module="skills", expected_revision=raw.get("expected_revision", row.revision), config=value
            )
            return {**studio.get_prompt(stage_id, value), "revision": revision,
                    **await versions.detail(conn, stage_id, value)}

    @router.put(
        "/api/skill-evolution/prompts/{stage_id}",
        summary="保存阶段提示词配置",
        description="向指定阶段提交修改，可用 expected_revision 校验版本；返回更新后的阶段配置。",
    )
    async def save(stage_id: str, request: Request):
        return await update(stage_id, request)

    @router.post(
        "/api/skill-evolution/prompts/{stage_id}/reset",
        summary="恢复阶段默认提示词",
        description="按 stage_id 重置该阶段的自定义设置，返回重置后的配置。",
    )
    async def reset(stage_id: str, request: Request):
        return await update(stage_id, request, True)

    @router.get(
        "/api/skill-evolution/settings",
        summary="查看进化与验证策略",
        description="返回 evolve、validation 和 revision；区分进化触发方式、自动评估开关与发布模式。",
    )
    async def process():
        from ..config import DEFAULT_SKILLS_CONFIG
        row = await read()
        evolve_keys = (
            "ma_evidence_ranges",
            "evolution_max_sessions", "min_group_sessions", "min_group_users",
            "evolution_trigger_mode", "evolution_interval_seconds", "bundle_allow_delete",
            blacklist.ENABLED,
            "experience_trigger_mode", "experience_interval_seconds",
            "bundle_prompt_max_bytes", "bundle_edit_max_bytes", "bundle_text_extensions",
        )
        validation_keys = ("auto_evaluate", "publish_mode", "assessment_timeout_seconds")
        return {
            "evolve": {k: row.config.get(k, DEFAULT_SKILLS_CONFIG[k]) for k in evolve_keys},
            "validation": {k: row.config.get(k, DEFAULT_SKILLS_CONFIG[k]) for k in validation_keys},
            "revision": row.revision,
        }

    @router.put(
        "/api/skill-evolution/settings",
        summary="更新进化与验证策略",
        description=(
            "提交读到的 revision 及 evolve 或 validation 改动。MA 证据范围可按连接、原生 Skill、版本和时间限定。"
        ),
    )
    async def process_save(request: Request):
        actor(request)
        raw = await read_json(request)
        if set(raw) - {"evolve", "validation", "revision"}:
            raise HTTPException(400, "expected evolve and validation settings")
        async with tx.tenant_tx(current_tenant_id()) as conn:
            row = await configs.read_tenant_module(conn, "skills")
            evolve_allowed = {
                "ma_evidence_ranges",
                "evolution_max_sessions", "min_group_sessions", "min_group_users",
                "evolution_trigger_mode", "evolution_interval_seconds", "bundle_allow_delete",
                blacklist.ENABLED,
                "experience_trigger_mode", "experience_interval_seconds",
                "bundle_prompt_max_bytes", "bundle_edit_max_bytes", "bundle_text_extensions",
            }
            validation_allowed = {"auto_evaluate", "publish_mode", "assessment_timeout_seconds"}
            evolve = raw.get("evolve", {})
            validation = raw.get("validation", {})
            if (
                not isinstance(evolve, dict) or set(evolve) - evolve_allowed
                or not isinstance(validation, dict) or set(validation) - validation_allowed
            ):
                raise HTTPException(400, "unsupported process parameter")
            if evolve.get("evolution_trigger_mode", "manual") not in {"manual", "automatic"}:
                raise HTTPException(400, "evolution_trigger_mode must be manual or automatic")
            if blacklist.ENABLED in evolve and (
                type(evolve[blacklist.ENABLED]) is not bool or type(raw.get("revision")) is not int
            ):
                raise HTTPException(400, "blacklist setting requires a boolean value and settings revision")
            if "ma_evidence_ranges" in evolve:
                from ..evolution.evidence_range import validate_ranges
                if type(raw.get("revision")) is not int:
                    raise HTTPException(400, "revision required to confirm MA evidence ranges")
                try:
                    evolve["ma_evidence_ranges"] = validate_ranges(evolve["ma_evidence_ranges"])
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from None
            interval = evolve.get("evolution_interval_seconds", 600)
            if type(interval) is not int or not 60 <= interval <= 604800:
                raise HTTPException(400, "evolution_interval_seconds must be 60..604800")
            mode = evolve.get("experience_trigger_mode", "inherit")
            if not isinstance(mode, str) or mode not in {"inherit", "manual", "automatic"}:
                raise HTTPException(400, "experience_trigger_mode must be inherit, manual or automatic")
            interval = evolve.get("experience_interval_seconds", 120)
            if type(interval) is not int or not 30 <= interval <= 604800:
                raise HTTPException(400, "experience_interval_seconds must be 30..604800")
            if validation.get("publish_mode", "manual") not in {"manual", "automatic"}:
                raise HTTPException(400, "publish_mode must be manual or automatic")
            if "auto_evaluate" in validation and type(validation["auto_evaluate"]) is not bool:
                raise HTTPException(400, "auto_evaluate must be boolean")
            if "assessment_timeout_seconds" in validation:
                timeout = validation["assessment_timeout_seconds"]
                if timeout is not None and (type(timeout) is not int or not 1 <= timeout <= 2**53 - 1):
                    raise HTTPException(400, "assessment_timeout_seconds must be null or a positive safe integer")
            extensions = evolve.get("bundle_text_extensions")
            if extensions is not None and (
                not isinstance(extensions, list) or not extensions or len(extensions) > 20
                or any(not isinstance(v, str) or not re.fullmatch(r"\.[a-z0-9]{1,12}", v)
                       for v in extensions)
            ):
                raise HTTPException(400, "bundle_text_extensions must contain file extensions")
            for field in ("min_group_sessions", "min_group_users"):
                if field in evolve and (type(evolve[field]) is not int or not 1 <= evolve[field] <= 100):
                    raise HTTPException(400, field + " must be 1..100")
            await configs.write_tenant_module(
                conn,
                module="skills",
                expected_revision=raw.get("revision", row.revision),
                config={**row.config, **evolve, **validation},
            )
        return await process()

    @router.post(
        "/api/skill-evolution/blacklist/draft", status_code=202,
        summary="从候选驳回反馈生成进化黑名单提示词草稿",
        description="使用当前版本及本租户最近的驳回反馈生成草稿，不修改已选用版本或功能开关。",
    )
    async def draft_blacklist(request: Request):
        reviewer = actor(request)
        raw = await read_json(request)
        if set(raw) != {"expected_revision"} or type(raw["expected_revision"]) is not int:
            raise HTTPException(400, "blacklist draft requires the current settings revision")
        tenant = current_tenant_id()
        job_id = command_id(request, "blacklist-draft")
        async with tx.tenant_tx(tenant) as conn:
            if request.headers.get("idempotency-key"):
                await lock_key(conn, tenant, f"command:{job_id}")
                existing = await EvolutionRepository(tx).command(conn, job_id)
                if existing:
                    if existing["request_hash"] != digest(raw):
                        raise HTTPException(409, "Idempotency-Key was used for a different command")
                    return accepted(existing)
            row = await configs.read_tenant_module(conn, "skills")
            if raw["expected_revision"] != row.revision:
                raise HTTPException(409, "配置已更新，请刷新提示词后再生成草稿")
            sources = await CandidateRepository(tx).rejection_sources(conn, tenant)
            if not sources:
                raise HTTPException(409, "暂无可用于生成草稿的驳回反馈")
            command, _ = await enqueue_command(
                conn, services, tenant_id=tenant, command_id=job_id,
                kind="skill.evolve", request=raw, payload={
                    "operation": blacklist.DRAFT_OPERATION, "config_revision": row.revision,
                    "config": studio.pin_prompts(row.config, (blacklist.STAGE,)),
                    "rejections": sources, "actor": reviewer,
                },
            )
        return accepted(command)

    @router.get(
        "/api/skill-evolution/session-samples",
        summary="选择提示词测试会话",
        description="按 limit 获取可用会话的 session_id，供阶段提示词测试使用。",
    )
    async def samples(limit: int = 50):
        async with tx.tenant_tx(current_tenant_id()) as conn:
            rows = await SessionQueries(tx).evolution_page(conn, limit=min(200, max(1, limit)))
        return {"sessions": [{"session_id": r["session_id"], "user_alias": r["user_id"]} for r in rows]}

    @router.post(
        "/api/skill-evolution/prompts/{stage_id}/test", status_code=202,
        summary="用指定会话测试阶段提示词",
        description="提交 session_id，可带 prompt；后台任务完成后核对测试结果。",
    )
    async def test(stage_id: str, request: Request):
        reviewer = actor(request)
        raw = await read_json(request)
        if set(raw) - {"session_id", "prompt"} or stage_id not in studio._STAGE_CATALOG:
            raise HTTPException(400, "expected Session and current Prompt stage")
        if studio._STAGE_CATALOG[stage_id].get("text_only"):
            raise HTTPException(400, "this stage requires task-specific input")
        async with tx.tenant_tx(current_tenant_id()) as conn:
            row = await configs.read_tenant_module(conn, "skills")
            session = await SessionQueries(tx).get_session(conn, session_id=raw.get("session_id", ""))
            if not session:
                raise HTTPException(404, "Session not found")
            snapshot = await asyncio.to_thread(services.extras["session_payloads"].get_session, session["content_ref"])
            snapshot = {**snapshot, "session_id": session["session_id"]}
            command, _ = await enqueue_command(
                conn,
                services,
                tenant_id=current_tenant_id(),
                command_id=command_id(request, "prompt-test"),
                kind="skill.evolve",
                request=raw,
                payload={
                    "operation": "prompt_test",
                    "config_revision": row.revision,
                    "config": row.config,
                    "stage_id": stage_id,
                    "session": snapshot,
                    "prompt": raw.get("prompt"),
                    "actor": reviewer,
                },
            )
        return accepted(command)

    return router
