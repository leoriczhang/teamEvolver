"""Candidate review API. Expensive evaluation and publish run on the Worker."""
from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from session_ingestion.queries import SessionQueries
from team_skills.api.common import read_json
from team_skills.api.store_scope import selected_connection
from team_skills.candidates.change_selection import MAX_GROUPS
from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.commands import enqueue_command
from team_skills.config import load_skills_config
from team_skills.evolution.candidate_pipeline import submit_validation
from team_skills.evolution.change_review import prepare_selection
from team_skills.evolution.evidence_range import range_inputs
from team_skills.evolution.experience.notes import (
    experience_filename,
    experience_title,
    legacy_experience_path,
    normalize_experience_directory,
    review_bundle,
)
from team_skills.evolution.experience.staging import published_experience_batch, stage_experience
from team_skills.evolution.history import candidate_baseline_bundle, candidate_payload, feedback
from team_skills.evolution.kernel.enums import SLUG_RE
from team_skills.evolution.rebase import candidate_on_head, current_baseline, same_identity
from team_skills.evolution.repository import EvolutionRepository, digest, lock_key
from team_skills.evolution.schedule import active_cycle
from team_skills.evolution.source_datasets import frozen_release_pair, release_batch_preview
from team_skills.library import frontmatter
from team_skills.library.bundle import diff_skill_bundles
from team_skills.library.publication_policy import (
    canonical_experience_path,
    experience_path,
    has_experience_entry,
    safe_experience_markdown,
)
from team_skills.library.repository import SkillLibraryError, SkillLibraryRepository, SkillNotFound
from team_skills.library.store import evolution_skill_unmounted, skill_unmounted, snapshot
from team_skills.prompt_studio import blacklist
from teamEvolver.admin.authorization import require_tenant_admin
from teamEvolver.config_runtime import TenantConfigMissing
from teamEvolver.tenants.registry import current_tenant_id

REJECTION_CATEGORIES = frozenset({
    "", "insufficient_evidence", "unsuitable_approach", "team_policy", "deferred", "other",
})


def actor(request):
    user = getattr(request.state, "console_user", None)
    require_tenant_admin(user)
    return str(user.get("id") or user.get("username") or "")


def command_id(request, prefix):
    key = request.headers.get("idempotency-key", "")
    if len(key) > 200:
        raise HTTPException(400, "Idempotency-Key is too long")
    return prefix + ":" + (hashlib.sha256(key.encode()).hexdigest() if key else uuid.uuid4().hex)


def accepted(command):
    return JSONResponse(status_code=202, content={
        "status": "accepted", "job_id": command["command_id"],
        "status_url": f"/api/jobs/{command['command_id']}",
    })


def error(exc):
    return HTTPException(503 if isinstance(exc, TenantConfigMissing) else exc.status_code, str(exc))


def _materialized_experience(items, item, files, path):
    """Project one real Markdown file, collecting evidence from all its input drafts."""
    key = (item["connection_id"], item["skill_name"], item["status"], path)
    markdown = files[path].decode("utf-8", errors="replace")
    row = items.setdefault(key, {
        **item, "draft_id": digest(list(key)), "path": path, "markdown": markdown,
        "title": experience_title(markdown) or item["title"], "sources": [], "source_groups": [],
    })
    known = {(ref["session_id"], ref["turn"]) for ref in row["sources"]}
    for ref in item["sources"]:
        pair = (ref["session_id"], ref["turn"])
        if pair not in known:
            known.add(pair)
            row["sources"].append(ref)
    row["source_groups"] = sorted(set(row["source_groups"]) | set(item["source_groups"]))


def _superseded_experience_draft(draft, batch, archived_cutoff):
    """Keep past draft history separate after an operator replaces a Candidate's experience."""
    cutoff = batch.get("candidate_draft_cutoff")
    cutoff = datetime.fromisoformat(cutoff) if cutoff else archived_cutoff
    accepted = draft.get("accepted_at")
    return bool(cutoff and accepted and accepted <= cutoff)


def _review_note(draft, occupied):
    sources = draft["sources"]
    markdown = draft["markdown"].strip()
    path = draft["path"]
    if (not experience_path(path) or not safe_experience_markdown(markdown) or not isinstance(sources, list)
            or not sources or any(
                not isinstance(item, dict)
                or not isinstance(item.get("session_id"), str) or not item["session_id"]
                or type(item.get("turn")) is not int or item["turn"] < 1
                for item in sources
            )):
        return None
    path = canonical_experience_path(path)
    occupied = {canonical_experience_path(value) for value in occupied}
    if legacy_experience_path(path) or path in occupied:
        title = experience_title(markdown)
        if not title:
            return None
        path = experience_filename(title, set(occupied))
    return {"path": path, "markdown": markdown, "sources": sources}


def create_router(services, **kwargs):
    router = APIRouter(tags=["skill-evolution"])
    tx = services.tx
    repo = CandidateRepository(tx)
    config_repo = services.extras["config_repo"]

    async def disabled_replay(conn):
        lookup = services.extras.get("ma_disabled_replay_connections")
        return await lookup(conn) if lookup else {}

    @router.get(
        "/api/skill-candidates",
        summary="筛选待审或历史候选",
        description="用 scope、limit 和 offset 查询候选，compact 可缩减列表内容；取 candidate_id 读取完整详情。",
    )
    async def listing(scope: str = "open", limit: int = 20, offset: int = 0, compact: bool = False):
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                rows, total = await repo.list(conn, scope=scope, limit=limit, offset=offset, compact=compact)
                disabled = await disabled_replay(conn) if rows and scope in {"all", "open"} else {}
                page = [await candidate_payload(conn, tx, row, compact=compact, disabled_replay=disabled)
                        for row in rows]
        except SkillLibraryError as exc:
            raise error(exc) from exc
        return {"candidates": page, "total": total, "limit": min(200, max(1, limit)),
                "offset": max(0, offset), "has_more": max(0, offset) + len(page) < total}

    @router.get(
        "/api/skill-candidates/release-batch",
        summary="预览本批候选的小规模验收数据集",
        description="重复传入 candidate_id，最多五个。只预览有真实交付证据的来源和独立回归数据集，不启动回放。",
    )
    async def preview_release_batch(request: Request):
        actor(request)
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                return await release_batch_preview(
                    conn, tx, request.query_params.getlist("candidate_id"),
                    connection_id=selected_connection(request),
                )
        except SkillLibraryError as exc:
            raise error(exc) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post(
        "/api/skill-candidates/release-batch",
        summary="按已核对的数据集清单执行候选回放",
        description="提交预览的 candidate_ids、plan_hash 和 MA 连接，只有整批用例齐全且清单未变时才启动回放。",
    )
    async def run_release_batch(request: Request):
        reviewer = actor(request)
        body = await read_json(request)
        ids, plan_hash = body.get("candidate_ids"), body.get("plan_hash")
        connection = selected_connection(request)
        if (set(body) != {"candidate_ids", "plan_hash"} or not connection
                or not isinstance(ids, list) or not 1 <= len(ids) <= 5
                or any(not isinstance(i, str) or not 1 <= len(i) <= 200 for i in ids)
                or len(ids) != len(set(ids)) or not isinstance(plan_hash, str) or len(plan_hash) != 64):
            raise HTTPException(400, "Expected an MA connection, one to five candidate IDs and a preview plan hash")
        tenant = current_tenant_id()
        batch = command_id(request, "validate-batch")
        command_ids = {cid: f"{batch}:{index}" for index, cid in enumerate(sorted(ids))}
        try:
            async with tx.tenant_tx(tenant) as conn:
                repo = EvolutionRepository(tx)
                await lock_key(conn, tenant, f"command:{batch}")
                prior = [await repo.command(conn, command_ids[cid]) for cid in sorted(ids)]
                if any(prior):
                    if not all(command and command["payload"].get("release_plan_hash") == plan_hash
                               and command["payload"].get("candidate_id") == cid
                               and command["payload"].get("connection_id") == connection
                               for cid, command in zip(sorted(ids), prior)):
                        raise ValueError("Idempotency-Key was used for a different release batch")
                else:
                    plan = await release_batch_preview(conn, tx, ids, connection_id=connection)
                    if not plan["ready"]:
                        raise ValueError("Release batch is missing verified source or independent regression Cases")
                    if plan["plan_hash"] != plan_hash:
                        raise ValueError("Release batch changed; refresh its preview")
                    config = await load_skills_config(config_repo, conn)
                    for cid in sorted(ids):
                        await submit_validation(
                            conn, services, tenant_id=tenant, candidate_id=cid, command_id=command_ids[cid],
                            config=config, actor=reviewer, revision=plan["candidates"][cid]["revision"],
                            validation_method="full_ab", release_inputs=await frozen_release_pair(conn, tx, plan, cid),
                        )
        except (SkillLibraryError, TenantConfigMissing) as exc:
            raise error(exc) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return JSONResponse(status_code=202, content={"plan_hash": plan_hash, "job_ids": command_ids})

    @router.get(
        "/api/skill-candidates/{candidate_id}/detail",
        summary="审阅候选差异与证据",
        description="按 candidate_id 核对文件改动、来源与 candidate_revision；include_replay 控制是否包含回放信息。",
    )
    async def detail(candidate_id: str, include_replay: bool = True):
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                return await candidate_payload(
                    conn, tx, await repo.require(conn, candidate_id), include_replay=include_replay,
                    disabled_replay=await disabled_replay(conn),
                )
        except SkillLibraryError as exc:
            raise error(exc) from exc

    @router.patch(
        "/api/skill-candidates/{candidate_id}/feedback",
        summary="记录候选审阅反馈",
        description="对指定候选提交反馈标记并返回最新反馈记录；标记反馈本身不会发布。",
    )
    async def mark(candidate_id: str, request: Request):
        reviewer = actor(request)
        body = await read_json(request)
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                item = await repo.set_marks(
                    conn, tenant_id=current_tenant_id(), candidate_id=candidate_id, changes=body, actor=reviewer,
                )
                return {"job_id": candidate_id, "feedback": feedback(item, await repo.events(conn, candidate_id))}
        except SkillLibraryError as exc:
            raise error(exc) from exc

    @router.put(
        "/api/skill-candidates/{candidate_id}/content",
        summary="修改候选 Skill 内容",
        description="可带 candidate_revision 校验审阅的版本。更新成功后返回候选详情；不能在此重命名 Skill。",
    )
    async def edit(candidate_id: str, request: Request):
        reviewer = actor(request)
        body = await read_json(request)
        if set(body) - {"name", "description", "category", "content", "candidate_revision"}:
            raise HTTPException(400, "unknown candidate content field")
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                config = await load_skills_config(config_repo, conn)
                item = await repo.require(conn, candidate_id, for_update=True)
                if "name" in body and body["name"] != item["skill_name"]:
                    raise HTTPException(400, "candidate skill cannot be renamed")
                bundle = await repo.read_bundle(conn, candidate_id)
                split = frontmatter.split_skill_md(bundle["SKILL.md"].decode())
                fields = frontmatter._load_frontmatter_from_raw(bundle["SKILL.md"].decode())
                bundle["SKILL.md"] = frontmatter.render_skill_md(
                    name=item["skill_name"], description=body.get("description", fields["description"]),
                    category=body.get("category", fields.get("category", "general")),
                    content=body.get("content", split[1]),
                    extra_frontmatter={k: v for k, v in fields.items() if k not in {"name", "description", "category"}},
                ).encode()
                changed = await repo.revise_content(
                    conn, tenant_id=current_tenant_id(), candidate_id=candidate_id, bundle=bundle,
                    limits=config.bundle_limits, actor=reviewer, expected_revision=body.get("candidate_revision"),
                )
                return await candidate_payload(conn, tx, changed, disabled_replay=await disabled_replay(conn))
        except (SkillLibraryError, TenantConfigMissing) as exc:
            raise error(exc) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    async def select_changes(candidate_id, request, *, apply):
        reviewer = actor(request)
        body = await read_json(request)
        revision, ids, preview_tree = (
            body.get("candidate_revision"), body.get("selected_change_ids"), body.get("preview_tree_sha256"),
        )
        fields = {"candidate_revision", "selected_change_ids"} | ({"preview_tree_sha256"} if apply else set())
        if (set(body) != fields or type(revision) is not int or revision < 1
                or not isinstance(ids, list) or not 1 <= len(ids) <= MAX_GROUPS
                or any(not isinstance(value, str) or not 1 <= len(value) <= 64 for value in ids)
                or len(ids) != len(set(ids))
                or (apply and (not isinstance(preview_tree, str) or len(preview_tree) != 64))):
            raise HTTPException(400, "需要候选修订号、所选改动 ID，应用时还需要预览包指纹")
        tenant = current_tenant_id()
        try:
            async with tx.tenant_tx(tenant) as conn:
                library = SkillLibraryRepository(tx)
                item = await repo.require(conn, candidate_id)
                if apply:
                    head = await library.lock_evolution_head(conn, item["skill_name"])
                    item = await repo.require(conn, candidate_id, for_update=True)
                else:
                    head = await library.get_skill(conn, item["skill_name"], include_deleted=True)
                if item["revision"] != revision or item["status"] != "open":
                    raise CandidateStateError("候选已更新或正在处理，请重新加载后再选择")
                if not current_baseline(item, head):
                    raise CandidateStateError("Skill 基线已变化，请先更新候选基线并核对差异")
                config = await load_skills_config(config_repo, conn)
                baseline = await candidate_baseline_bundle(conn, tx, item)
                candidate = await repo.read_bundle(conn, candidate_id)
                bundle, update = await asyncio.to_thread(
                    prepare_selection, item, baseline, candidate, ids, config.bundle_limits,
                )
                diff = update["bundle_diff"]
                if not apply:
                    return {"candidate_revision": revision, "bundle_diff": diff}
                if preview_tree != diff["after_tree_sha256"]:
                    raise CandidateStateError("所选改动与上次预览不一致，请重新预览")
                changed = await repo.select_changes(
                    conn, tenant_id=tenant, item=item, bundle=bundle, actor=reviewer, detail=update,
                )
                return await candidate_payload(
                    conn, tx, changed, include_replay=False, disabled_replay=await disabled_replay(conn),
                )
        except (SkillLibraryError, TenantConfigMissing) as exc:
            raise error(exc) from exc

    @router.post(
        "/api/skill-candidates/{candidate_id}/changes/preview",
        summary="预览候选所选改动，不保存",
        description="提交 candidate_revision 和 selected_change_ids，返回重组后的文件差异和包指纹。",
    )
    async def preview_changes(candidate_id: str, request: Request):
        return await select_changes(candidate_id, request, apply=False)

    @router.put(
        "/api/skill-candidates/{candidate_id}/changes",
        summary="保存所选改动为候选新修订，不发布",
        description="提交候选修订号、所选改动 ID 与预览包指纹。应用后重新验证新修订，再发起发布。",
    )
    async def apply_changes(candidate_id: str, request: Request):
        return await select_changes(candidate_id, request, apply=True)

    async def submit(candidate_id, request, mode, revision=None, validation_method="auto", confirmation_reason=""):
        reviewer = actor(request)
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                config = await load_skills_config(config_repo, conn)
                command = await submit_validation(
                    conn, services, tenant_id=current_tenant_id(), candidate_id=candidate_id,
                    command_id=command_id(request, "validate"), config=config, actor=reviewer,
                    revision=revision, mode=mode, validation_method=validation_method,
                    confirmation_reason=confirmation_reason,
                )
            return accepted(command)
        except (SkillLibraryError, TenantConfigMissing) as exc:
            raise error(exc) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.post(
        "/api/skill-candidates/{candidate_id}/evaluate",
        summary="评估候选，不发布",
        description=(
            "可提交 `{\"validation_method\":\"auto\"}`，或明确选择 candidate_execution、full_ab。按任务回执等待，"
            "再查看候选详情中的评估证据。"
        ),
    )
    async def evaluate(candidate_id: str, request: Request):
        body = await read_json(request)
        if set(body) - {"validation_method"}:
            raise HTTPException(400, "evaluate accepts optional validation_method")
        return await submit(candidate_id, request, "evaluate", validation_method=body.get("validation_method", "auto"))

    @router.post(
        "/api/skill-candidates/{candidate_id}/validate",
        summary="按评估结论或人工确认发布候选",
        description=(
            "提交 mode（auto 或 confirm）及已审阅的 candidate_revision；人工确认可附 confirmation_reason。"
            "受理后跟踪任务，并回读最终版本。"
        ),
    )
    async def validate(candidate_id: str, request: Request):
        body = await read_json(request)
        mode = body.get("mode", "auto")
        if set(body) - {"mode", "candidate_revision", "validation_method", "confirmation_reason"} or (
            mode not in ("auto", "confirm", "force")
        ):
            raise HTTPException(400, "Publication mode must be auto or confirm")
        reason = body.get("confirmation_reason", "")
        if not isinstance(reason, str) or len(reason) > 2000 or (reason and mode == "auto"):
            raise HTTPException(400, "Confirmation reason must be text (up to 2000 characters)")
        return await submit(candidate_id, request, mode, body.get("candidate_revision"),
                            body.get("validation_method", "auto"), reason.strip())

    @router.post(
        "/api/skill-candidates/{candidate_id}/reject",
        summary="驳回候选",
        description="驳回候选并可附原因分类和说明；成功时返回 rejected 和审阅反馈。",
    )
    async def reject(candidate_id: str, request: Request):
        reviewer = actor(request)
        body = await read_json(request)
        category, reason, revision = body.get("category", ""), body.get("reason", ""), body.get("candidate_revision")
        if (set(body) - {"category", "reason", "candidate_revision"}
                or not isinstance(category, str)
                or category not in REJECTION_CATEGORIES
                or not isinstance(reason, str) or len(reason) > 2000 or "\0" in reason
                or (revision is not None and (type(revision) is not int or revision < 1))):
            raise HTTPException(400, "invalid candidate rejection feedback")
        rejection = {key: value for key, value in {"category": category, "reason": reason.strip()}.items() if value}
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                item = await repo.require(conn, candidate_id, for_update=True)
                if item["status"] != "rejected":
                    item = await repo.transition(
                        conn, tenant_id=current_tenant_id(), candidate_id=candidate_id, to_status="rejected",
                        actor=reviewer, reason="manual review", expected_revision=revision,
                        decision={"status": "rejected", "mode": "manual", "accepted": False,
                                  **({"rejection": rejection} if rejection else {})},
                    )
                return {"status": "rejected", "feedback": feedback(item, await repo.events(conn, candidate_id))}
        except SkillLibraryError as exc:
            raise error(exc) from exc

    @router.get(
        "/api/skill-evolution/preview",
        summary="预览下一轮进化的证据范围",
        description="查看 eligible、batch、remaining 和 active_job_id。预览不会启动进化。",
    )
    async def preview(request: Request):
        actor(request)
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                config = await load_skills_config(config_repo, conn)
                now = await conn.fetchval("SELECT clock_timestamp()")
                connection = selected_connection(request) if services.extras.get("cloud_skill_provider") else ""
                counts = await range_inputs(conn, EvolutionRepository(tx), tx, {
                    "config": config.config, "accepted_at": now.isoformat(),
                    "connection_id": connection,
                }, preview=True)
                return {**counts, "active_job_id": await active_cycle(conn, tx.pool.schema)}
        except TenantConfigMissing as exc:
            raise error(exc) from exc

    @router.post(
        "/api/skill-evolution/trigger",
        summary="开始一轮 Skill 进化",
        description=(
            "传空对象按当前策略运行。重处理历史归档须显式传 session_ids 和 reprocess=true，可加 target_skill；"
            "按 job_id 查看本轮结果。"
        ),
    )
    async def trigger(request: Request):
        reviewer = actor(request)
        body = await read_json(request)
        ids = body.get("session_ids", [])
        if set(body) - {"session_ids", "reprocess", "target_skill"} or not isinstance(ids, list) or len(ids) > 200:
            raise HTTPException(400, "trigger accepts at most 200 session_ids; no identity/config overrides")
        if any(not isinstance(value, str) or not value for value in ids):
            raise HTTPException(400, "session_ids must contain nonempty strings")
        reprocess = body.get("reprocess", False)
        if type(reprocess) is not bool or (reprocess and not ids):
            raise HTTPException(400, "reprocess must be boolean and requires explicit session_ids")
        target_skill = body.get("target_skill")
        if "target_skill" in body:
            if not reprocess or not isinstance(target_skill, str) or not SLUG_RE.fullmatch(target_skill):
                raise HTTPException(400, "target_skill requires reprocess and a valid Skill name")
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                config = await load_skills_config(config_repo, conn)
                now = await conn.fetchval("SELECT clock_timestamp()")
                from team_skills.library.store import snapshot
                cloud = snapshot(tx)
                command, _ = await enqueue_command(
                    conn, services, tenant_id=current_tenant_id(), command_id=command_id(request, "evolve"),
                    kind="skill.evolve", request=body, payload={
                        "session_ids": ids, "reprocess": reprocess, "actor": reviewer, "config": config.config,
                        "config_revision": config.revision, "accepted_at": now.isoformat(),
                        "connection_id": cloud.selected if cloud is not None else "",
                        **({"target_skill": target_skill} if target_skill else {}),
                    },
                )
            return accepted(command)
        except (SkillLibraryError, TenantConfigMissing) as exc:
            raise error(exc) from exc

    @router.post(
        "/api/skill-evolution/experience", status_code=202,
        summary="从历史会话提炼成功经验",
        description=(
            "提交同一连接的 1–10 个 TE 归档 session_ids 和 target_skill。按任务回执查看提炼结果，再决定是否采纳。"
        ),
    )
    async def experience(request: Request):
        reviewer = actor(request)
        body = await read_json(request)
        tenant = current_tenant_id()
        commands = EvolutionRepository(tx)
        try:
            async with tx.tenant_tx(tenant) as conn:
                config = await load_skills_config(config_repo, conn)
                maintenance = set(body) - {"target_skill", "connection_id"}
                if (maintenance in ({"normalize_paths"}, {"merge_topics"})
                        and {"target_skill", "connection_id"} <= set(body)):
                    operation = next(iter(maintenance))
                    name, connection = body["target_skill"], body["connection_id"]
                    if (body[operation] is not True or not isinstance(name, str)
                            or not SLUG_RE.fullmatch(name) or not isinstance(connection, str)
                            or len(connection) > 200):
                        raise HTTPException(400, "Specify a valid Skill and connection for experience maintenance")
                    selection = {"target_skill": name, "connection_id": connection, "team_target": not connection,
                                 "notes": [], operation: True}
                elif set(body) == {"draft_job_id"}:
                    draft_id = body["draft_job_id"]
                    if not isinstance(draft_id, str) or not draft_id.startswith("experience:") or len(draft_id) > 80:
                        raise HTTPException(400, "Invalid experience draft ID")
                    draft = await commands.command(conn, draft_id)
                    if not draft or draft["kind"] != "skill.experience":
                        raise HTTPException(404, "Experience draft not found")
                    previous = draft["result"] or {}
                    if not previous.get("notes") or previous.get("status") == "candidate_created":
                        raise HTTPException(409, "This job has no unstaged experience draft")
                    selection = {k: draft["payload"][k] for k in ("target_skill", "connection_id")}
                    selection["team_target"] = draft["payload"].get("team_target", False)
                    selection["notes"] = previous["notes"]
                else:
                    ids, name, connection = (body.get(k) for k in ("session_ids", "target_skill", "connection_id"))
                    if (set(body) - {"session_ids", "target_skill", "connection_id"} or
                            not isinstance(ids, list) or not 1 <= len(ids) <= 10 or
                            any(not isinstance(s, str) or not s.strip() or len(s) > 512 for s in ids) or
                            not isinstance(name, str) or not SLUG_RE.fullmatch(name) or
                            (connection is not None and (not isinstance(connection, str) or len(connection) > 200))):
                        raise HTTPException(400, "Specify 1–10 archived Session IDs and a valid target Skill")
                    sources, source_connections = [], set()
                    for sid in dict.fromkeys(s.strip() for s in ids):
                        source = await SessionQueries(tx).get_session(conn, session_id=sid)
                        if not source or not source["content_ref"] or not source["content_hash"]:
                            raise HTTPException(404, f"Readable Session archive not found: {sid}")
                        source_connections.add(source["meta"].get("ma_connection_id") or "")
                        sources.append({k: source[k] for k in ("session_id", "content_ref", "content_hash")})
                    if len(source_connections) != 1 or (
                        connection is not None and connection not in source_connections
                    ):
                        raise HTTPException(400, "Select archived Sessions from the target Skill's connection")
                    connection = next(iter(source_connections))
                    selection = {
                        "operation": "historical", "target_skill": name, "connection_id": connection,
                        "sources": sources, "team_target": not connection,
                    }
                command, _ = await enqueue_command(
                    conn, services, tenant_id=tenant, command_id=command_id(request, "experience"),
                    kind="skill.experience", request=body, payload={
                        **selection, "actor": reviewer, "config": config.config, "config_revision": config.revision,
                    },
                )
            return accepted(command)
        except (SkillLibraryError, TenantConfigMissing) as exc:
            raise error(exc) from exc

    @router.get(
        "/api/skill-evolution/experience",
        summary="查看近期成功经验任务",
        description="返回 jobs；从任务记录查状态、错误以及后续需要审阅的草稿。",
    )
    async def experiences(request: Request):
        actor(request)
        async with tx.tenant_tx(current_tenant_id()) as conn:
            jobs = await EvolutionRepository(tx).manual_experience_jobs(conn)
            for job in jobs:
                if not job["outcome"]:
                    task = await services.tasks.get(conn, task_id=job["command_id"])
                    job.update(task_status=task["status"] if task else "unavailable",
                               error_code=task.get("error_code") if task else None)
        return {"jobs": jobs}

    @router.get(
        "/api/skill-evolution/experience/drafts",
        summary="查看可审阅的经验草稿",
        description="按 limit 读取草稿、来源及纳入候选或已发布内容的情况。",
    )
    async def experience_drafts(limit: int = 200):
        """Independent review queue, including notes from unfinished evolution cycles."""
        library, candidates = SkillLibraryRepository(tx), CandidateRepository(tx)
        async with tx.tenant_tx(current_tenant_id()) as conn:
            drafts = await EvolutionRepository(tx).experience_drafts(
                conn, limit=max(1, min(1000, limit)),
            )
            valid = [draft for draft in drafts if _review_note(draft, ())]
            topic_candidates = await candidates.live_experience_topics(conn, limit=max(1, min(1000, limit)))
            cleanup_cutoffs = await candidates.experience_cleanup_cutoffs(conn)
            entries = [entry for item in topic_candidates for entry in item["detail"]["experience_batch"].get(
                "sources", [],
            )]
            sessions = sorted({source["session_id"] for entry in [*valid, *entries] for source in entry["sources"]})
            logical = await SessionQueries(tx).logical_session_ids(conn, sessions) if sessions else {}
            heads = {}
            for head in await library.list_skills(conn):
                heads.setdefault(head["name"], []).append(head)
            cloud = snapshot(tx)
            published, published_index, live, targets, items, seen = {}, {}, {}, {}, [], set()
            materialized = {}

            def source_groups(sources, connection_id):
                return sorted({digest(["ma", *logical[sid]]) if sid in logical else
                               digest(["archive", connection_id, sid])
                               for ref in sources if (sid := ref["session_id"])})

            for draft in valid:
                name = draft["skill_name"]
                if cloud and cloud.retired(name, connection_id=draft["connection_id"]):
                    continue
                markdown = draft["markdown"].strip()
                choices = [item for item in heads.get(name, []) if not draft["connection_id"]
                           or item.get("connection_id") == draft["connection_id"]]
                head = choices[0] if len(choices) == 1 else None
                if skill_unmounted(head):
                    continue  # History remains queryable outside the active review queue.
                connection_id = (head or {}).get("connection_id") or draft["connection_id"]
                scope = (connection_id, name)
                signature = (*scope, markdown)
                if scope not in published:
                    if head and head.get("backend") == "managed-agents" and cloud:
                        published[scope] = cloud.bundles.get((connection_id, head["skill_id"], head["version"]), {})
                    else:
                        published[scope] = await library.read_version_bundle(
                            conn, name, head["version"], local=True,
                        ) if head else {}
                    live[scope] = {}
                    published_index[scope] = {}
                    if published[scope]:
                        batch = await published_experience_batch(conn, candidates, head)
                        published_index[scope] = batch.get("incorporated", {})
                        item = await candidates.live_for_skill(conn, name)
                        if item and same_identity(item, head):
                            targets[scope] = item
                            live[scope] = await candidates.read_bundle(conn, item["candidate_id"])
                key = digest(markdown)
                candidate_detail = (targets.get(scope) or {}).get("detail", {})
                batch = candidate_detail.get("experience_batch") or {}
                candidate_index = batch.get("incorporated", {})
                covered_ref = draft.get("covered")
                covered_path, covered_digest = (
                    covered_ref if isinstance(covered_ref, (list, tuple)) and len(covered_ref) == 2 else ("", "")
                )

                def locate(files, index):
                    path = index.get(key)
                    if path in files and experience_path(path):
                        return path
                    if (covered_path in files and experience_path(covered_path)
                            and digest(files[covered_path].decode("utf-8", errors="replace")) == covered_digest):
                        return covered_path
                    return next((p for p, data in files.items()
                                 if experience_path(p) and data.strip() == markdown.encode()), "")

                published_path = locate(published[scope], published_index[scope])
                candidate_path = locate(live[scope], candidate_index)
                if not published_path and _superseded_experience_draft(draft, batch, cleanup_cutoffs.get(scope)):
                    continue
                if published_path:
                    state = "published"
                elif not published[scope]:
                    state = "skill_unavailable"
                elif candidate_path:
                    state = "candidate"
                elif scope in targets:
                    state = ("candidate_publishing" if targets[scope]["validate_task_id"].startswith("ma-skill:")
                             or targets[scope]["decision"].get("status") == "accepted" else "ready_for_review")
                elif not has_experience_entry(published[scope]):
                    state = "first_entry_replay"
                else:
                    state = "ready_for_review"
                item = {
                    **{key: draft[key] for key in ("draft_id", "skill_name", "path", "markdown", "sources")},
                    "path": published_path or candidate_path or (
                        experience_filename(experience_title(markdown), set())
                        if legacy_experience_path(draft["path"]) and experience_title(markdown) else draft["path"]
                    ),
                    "connection_id": connection_id,
                    "target_candidate_id": (targets.get(scope) or {}).get("candidate_id", ""),
                    "source_groups": source_groups(draft["sources"], connection_id),
                    "title": draft["markdown"].splitlines()[0].lstrip("# ").strip(),
                    "status": state,
                }
                if published_path:
                    _materialized_experience(materialized, item, published[scope], published_path)
                elif candidate_path:
                    _materialized_experience(materialized, item, live[scope], candidate_path)
                elif signature not in seen:
                    items.append(item)
                    seen.add(signature)
            for candidate in topic_candidates:
                name, detail = candidate["skill_name"], candidate["detail"]
                choices = [head for head in heads.get(name, []) if same_identity(candidate, head)]
                if len(choices) != 1:
                    continue
                head = choices[0]
                if skill_unmounted(head):
                    continue
                connection_id = head.get("connection_id") or ""
                scope = connection_id, name
                files = live.get(scope)
                if not files:
                    files = await candidates.read_bundle(conn, candidate["candidate_id"])
                if scope not in published:
                    if cloud and head.get("backend") == "managed-agents":
                        published[scope] = cloud.bundles.get((connection_id, head["skill_id"], head["version"]), {})
                    else:
                        published[scope] = await library.read_version_bundle(conn, name, head["version"], local=True)
                batch = detail["experience_batch"]
                evidence = {entry["path"]: entry["sources"] for entry in batch.get("sources", [])}
                for path in batch["topic_paths"]:
                    if path not in files or not experience_path(path):
                        continue
                    if path in published.get(scope, {}) and files[path] == published[scope][path]:
                        continue
                    sources = evidence.get(path, [])
                    _materialized_experience(materialized, {
                        "skill_name": name, "title": path, "connection_id": connection_id, "sources": sources,
                        "target_candidate_id": candidate["candidate_id"], "status": "candidate",
                        "source_groups": source_groups(sources, connection_id),
                    }, files, path)
        items.extend(materialized.values())
        items.sort(key=lambda item: (item["status"] == "published", item["status"] == "candidate",
                                     item["status"] != "ready_for_review", item["skill_name"], item["title"]))
        return {"drafts": items, "total": len(items)}

    @router.post(
        "/api/skill-evolution/experience/drafts/publish",
        summary="将选中的经验草稿合入候选",
        description="提交 skill_name 和 1–1000 个 draft_ids，核对返回的候选或未变化状态。合入候选不等于线上发布。",
    )
    async def publish_experience_drafts(request: Request):
        """Recover older drafts into the Skill's publication candidate."""
        reviewer = actor(request)
        body = await read_json(request)
        name = str(body.get("skill_name") or "").strip()
        ids = body.get("draft_ids")
        expected_candidate = body.get("candidate_id", "")
        if (not name or not isinstance(ids, list) or not 1 <= len(ids) <= 1000
                or any(not isinstance(item, str) or len(item) != 64 for item in ids)
                or not isinstance(expected_candidate, str) or len(expected_candidate) > 150):
            raise HTTPException(400, "skill_name and 1–1000 draft_ids are required")
        ids = sorted(set(ids))
        library = SkillLibraryRepository(tx)
        try:
            async with tx.tenant_tx(current_tenant_id()) as conn:
                observed = await library.get_skill(conn, name)
            if await evolution_skill_unmounted(tx, observed):
                raise HTTPException(409, "This Skill is not mounted on the current MA Agent")
            async with tx.tenant_tx(current_tenant_id()) as conn:
                config = await load_skills_config(config_repo, conn)
                await library.lock_evolution_head(conn, name)
                try:
                    head, published = await library.read_current_bundle(conn, name)
                except SkillNotFound as exc:
                    raise HTTPException(404, f"Skill not found: {name}") from exc
                if skill_unmounted(head):
                    raise HTTPException(409, "This Skill is not mounted on the current MA Agent")
                connection_id = head.get("connection_id") or ""
                drafts = await EvolutionRepository(tx).experience_drafts(conn, limit=1000)
                by_id = {}
                for item in drafts:
                    if item["skill_name"] == name and item["connection_id"] in ("", connection_id):
                        by_id.setdefault(item["draft_id"], item)
                if any(item not in by_id for item in ids):
                    raise HTTPException(404, "Experience draft not found for this Skill")
                live = await repo.live_for_skill(conn, name)
                if live and not same_identity(live, head):
                    origin = live["detail"].get("baseline_identity") or {}
                    if not origin.get("connection_id") or origin["connection_id"] == connection_id:
                        raise HTTPException(409, "Candidate identity changed; refresh before merging this batch")
                    live = None  # A same-name Skill on another connection owns that Candidate.
                if expected_candidate and (live or {}).get("candidate_id") != expected_candidate:
                    raise HTTPException(409, "The selected Candidate changed; refresh before submitting this batch")
                target, base_detail = published, {}
                published_batch = await published_experience_batch(conn, repo, head)
                indexed = dict(published_batch.get("incorporated", {}))
                if live:
                    if (live["validate_task_id"].startswith("ma-skill:")
                            or live["decision"].get("status") == "accepted"):
                        raise HTTPException(409, "The Candidate has already started publishing; retry after readback")
                    target, base_detail = await candidate_on_head(conn, tx, item=live, head=head, latest=published)
                    if has_experience_entry(published) and not has_experience_entry(target):
                        raise HTTPException(
                            409, "The Candidate removes the experience entry; resolve this conflict first",
                        )
                    indexed.update((live["detail"].get("experience_batch") or {}).get("incorporated", {}))
                notes, occupied = [], set(target) | set(published)
                renamed = {}
                seen_bodies = {data.strip() for files in (published, target)
                               for path, data in files.items() if experience_path(path)}
                for item in ids:
                    note_body = by_id[item]["markdown"].strip().encode()
                    if indexed.get(digest(note_body.decode())) in target:
                        continue
                    if note_body in seen_bodies:
                        if live:
                            for old_path in sorted(target.keys() - published.keys()):
                                if not legacy_experience_path(old_path) or target[old_path].strip() != note_body:
                                    continue
                                if any(old_path.rsplit("/", 1)[-1].encode() in data
                                       for path, data in target.items() if path != old_path):
                                    raise HTTPException(
                                        409, f"Candidate references {old_path}; resolve before renaming",
                                    )
                                note = _review_note({**by_id[item], "path": old_path}, occupied)
                                if not note:
                                    raise HTTPException(422, "Experience draft did not pass review checks")
                                new_path = note["path"]
                                target[new_path] = target.pop(old_path)
                                occupied.add(new_path)
                                renamed[old_path] = new_path
                        continue
                    note = _review_note(by_id[item], occupied)
                    if not note:
                        raise HTTPException(422, "Experience draft did not pass review checks")
                    notes.append(note)
                    occupied.add(note["path"])
                    seen_bodies.add(note_body)
                if not notes and not renamed:
                    if live:
                        return {"status": "candidate_unchanged", "accepted": False,
                                "candidate_id": live["candidate_id"], "candidate_revision": live["revision"]}
                    return {"status": "unchanged", "accepted": False, "version": head["version"]}
                if notes:
                    bundle, status = review_bundle(target, notes, max_file_bytes=config.bundle_limits.max_file_bytes,
                                                   add_entry=True)
                else:
                    try:
                        bundle, status = normalize_experience_directory(target), "renamed"
                    except ValueError as exc:
                        raise HTTPException(409, str(exc)) from exc
                if bundle is None:
                    raise HTTPException(409, status)
                sources = [{"path": n["path"], "sources": n["sources"]} for n in notes]
                if live:
                    prior = live["detail"].get("experience_batch") or {}
                    merged = await repo.rebase(
                        conn, tenant_id=current_tenant_id(), item=live, bundle=bundle, limits=config.bundle_limits,
                        base_version=head["version"], actor=reviewer,
                        detail={
                            **base_detail, "bundle_diff": diff_skill_bundles(published, bundle),
                            "static_validation": {}, "replay_preparation": {},
                            "experience_batch": {
                                "draft_ids": sorted(set(prior.get("draft_ids") or []) | set(ids)),
                                "sources": [
                                    {**ref, "path": canonical_experience_path(renamed.get(ref["path"], ref["path"]))}
                                    for ref in prior.get("sources") or []
                                ] + sources,
                            },
                        },
                    )
                    return {"status": "merged_into_candidate", "accepted": False,
                            "candidate_id": merged["candidate_id"], "candidate_revision": merged["revision"]}
                staged, stage_status = await stage_experience(
                    conn, tx, tenant_id=current_tenant_id(), head=head, published=published, notes=notes,
                    limits=config.bundle_limits, actor=reviewer,
                )
                if not staged or stage_status != "candidate_created":
                    raise HTTPException(409, stage_status)
                return {"status": stage_status, "accepted": False,
                        "candidate_id": staged["candidate_id"], "candidate_revision": staged["revision"]}
        except SkillLibraryError as exc:
            raise error(exc) from exc

    @router.get(
        "/history",
        summary="查找 Skill 进化历史",
        description="返回历轮 cycles；可用 session_id 限定来源会话，用 limit 控制记录数。",
    )
    async def history(session_id: str = "", limit: int = 20):
        async with tx.tenant_tx(current_tenant_id()) as conn:
            rows = await EvolutionRepository(tx).history(conn, session_id=session_id, limit=limit)
        return {"reachable": True, "cycles": rows}

    @router.get(
        "/api/skill-evolution/jobs/{job_id}/result",
        summary="读取进化任务的业务结果",
        description="用任务回执中的 job_id 读取 result。若为进化轮次，从 evolutions 查看候选 ID 或跳过原因。",
    )
    async def result(job_id: str, request: Request):
        if job_id.startswith(("experience:", "daily-report:", "blacklist-draft:")):
            actor(request)
        async with tx.tenant_tx(current_tenant_id()) as conn:
            command = await EvolutionRepository(tx).command(conn, job_id)
        if command is None:
            raise HTTPException(404, "skill command not found")
        config = command["payload"].get("config") or {}
        frozen = config.get("prompt_snapshot", {})
        shared = frozen.get(blacklist.STAGE) if (
            config.get(blacklist.ENABLED) is True and blacklist.TARGET_STAGES.intersection(frozen)
            and job_id.startswith(("evolve:", "experience:"))
        ) else None
        return {"job_id": job_id, "result": command["result"], **({
            "pinned_prompts": {stage: {"version": p["version"], "sha256": p["sha256"]}
                               for stage, p in frozen.items() if stage != blacklist.STAGE or shared}
        } if frozen else {}), **({
            "evolution_blacklist": {"version": shared["version"], "sha256": shared["sha256"]}
        } if shared else {})}

    return router
