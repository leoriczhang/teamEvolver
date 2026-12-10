"""Dataset API backed by immutable PG revisions and persistent Worker tasks."""
from __future__ import annotations

import io
import json
import zipfile
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import Response
from starlette.exceptions import HTTPException

from team_skills.library.queries import pinned_treatment
from teamEvolver.tenants.registry import current_tenant_id

from ..commands import enqueue
from ..config import run_options
from ..datasets.repository import DatasetRepository
from ..datasets.schema import CANDIDATE_SOURCE, make_document, normalize_document
from ..datasets.selection import select_cases
from ..queries import present_run
from ..repository import ReplayRepository
from .common import ERRORS, actor, body, error, identity


def create_router(services):
    router = APIRouter(tags=["datasets"])
    repo = DatasetRepository(services.tx)
    runs = ReplayRepository(services.tx)
    tx = services.tx

    def require_editable(document):
        if document["source"].get("kind") == CANDIDATE_SOURCE:
            raise ValueError("Automatically generated Candidate Source Datasets are immutable")

    @router.get(
        "/api/datasets",
        summary="查找测试数据集",
        description="purpose=candidate_source 查候选来源，historical_regression 查历史回归；支持关键词及分页。",
    )
    async def listing(search: str = "", limit: int = 100, offset: int = 0,
                      purpose: Literal["", "historical_regression", "candidate_source"] = ""):
        async with tx.tenant_tx(current_tenant_id()) as conn:
            rows = await repo.list(conn, search=search, limit=limit, offset=offset, purpose=purpose)
            total = await repo.count(conn, search=search, purpose=purpose)
        return {"datasets": rows, "total": total, "limit": limit, "offset": offset}

    @router.post(
        "/api/datasets", status_code=201,
        summary="创建测试数据集",
        description="可提交 name 和 TE 归档 session_ids 建立历史回归数据集。保留返回的数据集标识，核对用例后再运行。",
    )
    async def save(request: Request):
        actor(request)
        raw = await body(request)
        files = raw.pop("files", None)
        expected = raw.pop("expected_revision", None)
        try:
            if "session_ids" in raw or "filters" in raw:
                if set(raw) - {"name", "description", "session_ids", "filters"}:
                    raise ValueError("unsupported Dataset selection field")
                async with tx.tenant_tx(current_tenant_id()) as conn:
                    cases = await select_cases(conn, services, {
                        key: raw[key] for key in ("session_ids", "filters") if key in raw
                    })
                    skills = sorted({skill for case in cases for skill in case["skill_ids"]})
                    document = make_document(
                        dataset_id=repo.new_id(), name=raw["name"], description=raw.get("description", ""),
                        cases=cases, skills=skills, source={"kind": "sessions", "filters": raw.get("filters", {})},
                    )
                    return await repo.save(conn, tenant_id=current_tenant_id(), document=document)
            document = normalize_document(raw, default_dataset_id=repo.new_id(), allow_empty=True)
            if document["dataset_id"].startswith("candidate-source-"):
                raise ValueError("Candidate Source Dataset IDs are reserved for the Worker")
            require_editable(document)
            async with tx.tenant_tx(current_tenant_id()) as conn:
                return await repo.save(conn, tenant_id=current_tenant_id(), document=document,
                                       files=files, expected_revision=expected)
        except ERRORS as exc:
            raise error(exc) from exc

    @router.get(
        "/api/datasets/{dataset_id}",
        summary="查看数据集和用例",
        description="用 dataset_id 读取数据集，支持搜索及分页；从列表取 case_id 查询单条用例。",
    )
    async def detail(dataset_id: str, search: str = "", limit: int = 100, offset: int = 0):
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                return await repo.page(conn, dataset_id, search=search, limit=limit, offset=offset)
        except ERRORS as exc:
            raise error(exc) from exc

    @router.patch(
        "/api/datasets/{dataset_id}",
        summary="更新测试数据集",
        description="指定 dataset_id 提交修改，保存时校验数据集版本，避免覆盖其他修改。",
    )
    async def update(dataset_id: str, request: Request):
        actor(request)
        raw = await body(request)
        expected = raw.pop("expected_revision", None)
        if set(raw) - {"name", "description", "skills", "cases"}:
            raise HTTPException(400, "unsupported Dataset edit")
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                frozen = await repo.freeze(conn, dataset_id)
                require_editable(frozen["document"])
                document = {**frozen["document"], **raw}
                return await repo.save(conn, tenant_id=current_tenant_id(), document=document,
                                       expected_revision=expected)
        except ERRORS as exc:
            raise error(exc) from exc

    @router.get(
        "/api/datasets/{dataset_id}/cases/{case_id}",
        summary="读取一条测试用例",
        description="用 dataset_id 和 case_id 返回数据集当前保存的用例；历史运行输入请查运行用例接口。",
    )
    async def case_detail(dataset_id: str, case_id: str):
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                return await repo.get_case(conn, dataset_id, case_id)
        except ERRORS as exc:
            raise error(exc) from exc

    @router.post(
        "/api/datasets/{dataset_id}/cases",
        summary="追加归档会话为用例",
        description="提交 session_ids 指定 TE 归档，可带 expected_revision 防止并发覆盖。",
    )
    async def add_cases(dataset_id: str, request: Request):
        actor(request)
        raw = await body(request)
        expected = raw.pop("expected_revision", None)
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                frozen = await repo.freeze(conn, dataset_id)
                document = frozen["document"]
                require_editable(document)
                additions = await select_cases(conn, services, raw)
                source_ids = {c["provenance"].get("session_id") for c in document["cases"]}
                document["cases"].extend(c for c in additions if c["provenance"].get("session_id") not in source_ids)
                skills = sorted({s for c in document["cases"] for s in c["skill_ids"]})
                document["skills"] = [{"skill_id": s} for s in skills]
                return await repo.save(conn, tenant_id=current_tenant_id(), document=document,
                                       expected_revision=expected)
        except ERRORS as exc:
            raise error(exc) from exc

    @router.patch(
        "/api/datasets/{dataset_id}/cases/{case_id}",
        summary="编辑数据集中的用例",
        description="按 dataset_id 和 case_id 修改现有用例，返回更新结果。",
    )
    async def edit_case(dataset_id: str, case_id: str, request: Request):
        return await change_case(dataset_id, case_id, request, delete=False)

    @router.delete(
        "/api/datasets/{dataset_id}/cases/{case_id}",
        summary="从数据集移除用例",
        description="用 case_id 指定单条用例；删除整个数据集使用数据集删除接口。",
    )
    async def remove_case(dataset_id: str, case_id: str, request: Request):
        return await change_case(dataset_id, case_id, request, delete=True)

    async def change_case(dataset_id, case_id, request, delete):
        actor(request)
        raw = await body(request)
        expected = raw.pop("expected_revision", None)
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                frozen = await repo.freeze(conn, dataset_id)
                document = frozen["document"]
                require_editable(document)
                index = next(i for i, case in enumerate(document["cases"]) if case["case_id"] == case_id)
                if delete:
                    if raw:
                        raise ValueError("delete accepts only expected_revision")
                    document["cases"].pop(index)
                else:
                    document["cases"][index] = {**document["cases"][index], **raw}
                return await repo.save(conn, tenant_id=current_tenant_id(), document=document,
                                       expected_revision=expected)
        except StopIteration as exc:
            raise HTTPException(404, "Case not found") from exc
        except ERRORS as exc:
            raise error(exc) from exc

    @router.delete(
        "/api/datasets/{dataset_id}",
        summary="删除测试数据集",
        description="按 dataset_id 删除，成功时返回 deleted 和数据集 ID。",
    )
    async def remove(dataset_id: str, request: Request):
        actor(request)
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                require_editable(await repo.get(conn, dataset_id))
                await repo.delete(conn, tenant_id=current_tenant_id(), dataset_id=dataset_id)
            return {"deleted": True, "dataset_id": dataset_id}
        except ERRORS as exc:
            raise error(exc) from exc

    @router.get(
        "/api/datasets/{dataset_id}/export",
        summary="导出测试数据集",
        description="下载 ZIP 包，供离线核对用例和相关材料。",
    )
    async def export(dataset_id: str):
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                frozen = await repo.freeze(conn, dataset_id)
            output = io.BytesIO()
            with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("dataset.json", json.dumps(frozen["execution_document"], ensure_ascii=False))
            return Response(output.getvalue(), media_type="application/zip",
                            headers={"Content-Disposition": "attachment; filename=dataset.zip"})
        except ERRORS as exc:
            raise error(exc) from exc

    @router.post(
        "/api/datasets/{dataset_id}/runs", status_code=202,
        summary="执行一次历史回归",
        description="确认数据集有可用用例后可用空对象按默认参数启动；保留 run_id 查询实际执行和结果。",
    )
    async def start_run(dataset_id: str, request: Request):
        actor(request)
        raw = await body(request)
        try:
            run_options(raw)
            options = raw
            async with tx.tenant_tx(current_tenant_id()) as conn:
                frozen = await repo.freeze(conn, dataset_id)
                if frozen["document"]["source"].get("kind") in {CANDIDATE_SOURCE, "candidate_change_source"}:
                    raise ValueError("Evaluate a Candidate Source Dataset from the Candidate review queue")
                if not frozen["document"]["cases"]:
                    raise ValueError("Dataset run requires at least one valid Case")
                pinned = await pinned_treatment(conn, services.tx, frozen["document"]["skills"])
                frozen["skill_treatment"] = pinned["treatment"]
                frozen["skill_versions"] = pinned["versions"]
                record = await enqueue(
                    conn, services, tenant_id=current_tenant_id(), domain="dataset",
                    run_id=identity(request, "dataset"), subject_id=dataset_id,
                    request={"dataset_id": dataset_id, "options": options}, dataset=frozen, options=options,
                )
                return await present_run(conn, services, "dataset", record)
        except ERRORS as exc:
            raise error(exc) from exc

    @router.get(
        "/api/datasets/{dataset_id}/runs",
        summary="查看数据集的运行历史",
        description="按 dataset_id 分页列出历次运行，选择 run_id 查看详情。",
    )
    async def run_list(dataset_id: str, limit: int = 100, offset: int = 0):
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                await repo.head(conn, dataset_id)
                rows = await runs.list(conn, "dataset", dataset_id=dataset_id, limit=limit, offset=offset)
                total = await runs.count(conn, "dataset", dataset_id=dataset_id)
                return {"runs": [await present_run(conn, services, "dataset", row) for row in rows], "total": total}
        except ERRORS as exc:
            raise error(exc) from exc

    async def get_run(conn, dataset_id, run_id):
        record = await runs.get(conn, "dataset", run_id)
        if record["dataset_id"] != dataset_id:
            raise HTTPException(404, "Dataset run not found")
        return record

    @router.get(
        "/api/datasets/{dataset_id}/runs/{run_id}",
        summary="查看回归运行及用例进度",
        description="同时传 dataset_id 和 run_id，返回本轮运行详情与分页用例信息。",
    )
    async def run_detail(dataset_id: str, run_id: str, limit: int = 100, offset: int = 0):
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                presented = await present_run(conn, services, "dataset", await get_run(conn, dataset_id, run_id))
                presented["cases"] = presented["cases"][max(0, offset):max(0, offset) + min(500, max(1, limit))]
                return presented
        except ERRORS as exc:
            raise error(exc) from exc

    @router.get(
        "/api/datasets/{dataset_id}/runs/{run_id}/cases/{case_id}",
        summary="读取运行时固定的用例输入",
        description="按 run_id 和 case_id 返回当次实际使用的用例，与当前数据集版本可能不同。",
    )
    async def run_case(dataset_id: str, run_id: str, case_id: str):
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                record = await get_run(conn, dataset_id, run_id)
            return next(c for c in record["input"]["dataset"]["execution_document"]["cases"] if c["case_id"] == case_id)
        except StopIteration as exc:
            raise HTTPException(404, "saved Case not found") from exc
        except ERRORS as exc:
            raise error(exc) from exc

    @router.get(
        "/api/datasets/{dataset_id}/runs/{run_id}/results/{case_id}",
        summary="读取单条回归用例的结果",
        description="用 dataset_id、run_id、case_id 定位本次执行生成的结果。",
    )
    async def run_result(dataset_id: str, run_id: str, case_id: str):
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                await get_run(conn, dataset_id, run_id)
                results = await runs.cases(conn, "dataset", run_id)
            if case_id not in results:
                raise HTTPException(404, "Case result not available")
            return results[case_id]
        except ERRORS as exc:
            raise error(exc) from exc

    @router.post(
        "/api/datasets/{dataset_id}/runs/{run_id}/cancel",
        summary="取消一次数据集回归运行",
        description="用 dataset_id 和 run_id 指定运行，返回处理后的运行记录。",
    )
    async def cancel(dataset_id: str, run_id: str, request: Request):
        actor(request)
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                record = await get_run(conn, dataset_id, run_id)
                await services.tasks.request_cancel(conn, task_id=run_id)
                return await present_run(conn, services, "dataset", record)
        except ERRORS as exc:
            raise error(exc) from exc
    return router
