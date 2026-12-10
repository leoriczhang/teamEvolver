"""Explicit Skill/Memory Replay inputs and tenant scoped immutable run queries."""
from __future__ import annotations

import hashlib
from dataclasses import replace

from fastapi import APIRouter, Request
from starlette.exceptions import HTTPException
from starlette.responses import Response

from teamEvolver.storage.artifacts import PREFIX, SHA256
from teamEvolver.storage.postgres import PostgresObjectStore
from teamEvolver.tenants.registry import current_tenant_id

from .._util import stable_hash
from ..commands import enqueue
from ..config import run_options
from ..contracts import ReplaySpec, ReplayTreatment
from ..datasets.repository import DatasetRepository
from ..datasets.schema import DATASET_SCHEMA, normalize_document
from ..history import skill_history, skill_history_detail
from ..repository import ReplayRepository
from .common import ERRORS, accepted, actor, body, error, identity
from .datasets import present_run


def create_router(services):
    router = APIRouter(tags=["replay"])
    repo = ReplayRepository(services.tx)
    tx = services.tx

    @router.get(
        "/api/replay-artifacts/{content_hash}",
        summary="下载回放证据文件",
        description="从回放结果复制 content_hash，按 SHA-256 校验后返回二进制附件；内容不匹配返回 409。",
    )
    async def artifact(content_hash: str):
        if not SHA256.fullmatch(content_hash):
            raise HTTPException(400, "Invalid artifact SHA-256")
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                raw = await PostgresObjectStore(tx, current_tenant_id()).get(conn, PREFIX + content_hash)
        except FileNotFoundError as exc:
            raise HTTPException(404, "Artifact not found") from exc
        if hashlib.sha256(raw).hexdigest() != content_hash:
            raise HTTPException(409, "Artifact hash mismatch")
        return Response(raw, media_type="application/octet-stream", headers={
            "Content-Disposition": f'attachment; filename="{content_hash}.bin"',
            "ETag": f'"{content_hash}"', "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        })

    @router.post(
        "/api/replays/{domain}", status_code=202,
        summary="提交 Skill 或 Memory 对照回放",
        description=(
            "domain 为 skill 或 memory。提交 subject_id、dataset、baseline、candidate、runtime，可带 options；"
            "按回执等待后台执行。"
        ),
    )
    async def start(domain: str, request: Request):
        actor(request)
        raw = await body(request)
        if domain not in {"skill", "memory"}:
            raise HTTPException(400, "Replay domain must be skill or memory")
        required = {"subject_id", "dataset", "baseline", "candidate", "runtime"}
        if not required <= set(raw) or set(raw) - required - {"options"}:
            raise HTTPException(400, "expected subject_id, dataset, baseline, candidate, runtime and optional options")
        try:
            options = raw.get("options", {})
            run_options(options)
            document = normalize_document(raw["dataset"])
            if domain == "memory":
                for treatment in (raw["baseline"], raw["candidate"]):
                    if not isinstance(treatment, dict) or set(treatment) != {"revision", "content", "uri"}:
                        raise ValueError("Memory treatment requires revision, uri and content")
                    if not isinstance(treatment["content"], str) or not isinstance(treatment["revision"], str):
                        raise ValueError("Memory revision and content must be text")
                    if not treatment["revision"] or not isinstance(treatment["uri"], str):
                        raise ValueError("Memory revision and URI are required")
                if raw["baseline"]["uri"] != raw["candidate"]["uri"]:
                    raise ValueError("Memory branches must treat the same URI")
            if not isinstance(raw["runtime"], dict) or not isinstance(raw["runtime"].get("type"), str):
                raise ValueError("runtime.type is required")
            if not isinstance(raw["subject_id"], str) or not raw["subject_id"]:
                raise ValueError("subject_id is required")
            run_id = identity(request, domain)
            def treatment(value):
                if domain == "memory":
                    sha = hashlib.sha256(value["content"].encode()).hexdigest()
                    return ReplayTreatment("memory", value["revision"], value, content_hash=sha)
                if not isinstance(value, dict) or set(value) != {"revision", "payload"}:
                    raise ValueError("Skill treatment requires revision and immutable payload")
                return ReplayTreatment("skill_bundle", str(value["revision"]), value["payload"],
                                       content_hash=stable_hash(value["payload"]))
            spec = ReplaySpec(
                run_id=run_id, subject_kind=domain, subject_id=raw["subject_id"],
                subject_ids=tuple(ref["skill_id"] for ref in document["skills"]),
                dataset_format=DATASET_SCHEMA, cases=tuple(document["cases"]),
                baseline=treatment(raw["baseline"]), candidate=treatment(raw["candidate"]),
                runtime=raw["runtime"], limits=options, metadata={"dataset_hash": stable_hash(document)},
            )
            async with tx.tenant_tx(current_tenant_id()) as conn:
                # Inline materials are fixed and verified at acceptance.
                material_repo = DatasetRepository(tx)
                for case in document["cases"]:
                    case["materials"] = [await material_repo.material(conn, material) for material in case["materials"]]
                spec = replace(spec, cases=tuple(document["cases"]))
                record = await enqueue(conn, services, tenant_id=current_tenant_id(), domain=domain,
                                       run_id=run_id, subject_id=raw["subject_id"], request=raw, spec=spec,
                                       options=options)
            return accepted(record)
        except ERRORS as exc:
            raise error(exc) from exc

    @router.get(
        "/api/replays/skill",
        summary="查询候选的回放历史",
        description="可传 candidate_id 筛选，通过 limit 和 offset 分页找到 run_id。",
    )
    async def history(limit: int = 20, offset: int = 0, candidate_id: str = ""):
        async with tx.tenant_tx(current_tenant_id()) as conn:
            return await skill_history(
                conn, services, limit=min(100, max(1, limit)), offset=max(0, offset), candidate_id=candidate_id,
            )

    @router.get(
        "/api/replays/{domain}/{run_id}",
        summary="查看一次回放的结果",
        description="用 domain 和 run_id 查询；Skill 回放传 view=history 可查看候选历史证据。",
    )
    async def detail(domain: str, run_id: str, view: str = ""):
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                row = await repo.get(conn, domain, run_id)
                if domain == "skill" and view == "history":
                    return await skill_history_detail(conn, services, row)
                return await present_run(conn, services, domain, row)
        except ERRORS as exc:
            raise error(exc) from exc

    @router.get(
        "/api/replays/{domain}/{run_id}/input",
        summary="核对回放的固定输入",
        description="返回执行时保存的 spec、job 和 input_hash，用于确认本轮实际比较的内容。",
    )
    async def fixed_input(domain: str, run_id: str):
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                row = await repo.get(conn, domain, run_id)
            return {"spec": row["input"].get("spec"), "job": row["input"].get("job"), "input_hash": row["input_hash"]}
        except ERRORS as exc:
            raise error(exc) from exc
    return router
