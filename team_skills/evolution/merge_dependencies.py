"""Stage caller compatibility changes on their own Skill baselines, after a merge is staged."""
import asyncio
import json

from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.commands import enqueue_command
from team_skills.config import SkillsModuleConfig
from team_skills.evolution.consolidation import (
    ask,
    catalog,
    check_sources,
    finish,
    lock_inputs,
    ma_identity,
    read_inputs,
)
from team_skills.evolution.merge_bundle import check_output, describe
from team_skills.evolution.model import model_for
from team_skills.evolution.repository import digest
from team_skills.library.bundle import diff_skill_bundles, encode_bundle_payload
from team_skills.library.repository import SkillLibraryError
from team_skills.library.store import snapshot
from teamEvolver.prompts.skills.routing import DEPENDENCIES

OPERATION = "routing_dependencies"


async def report(conn, tx, item, data):
    await conn.execute(
        f"UPDATE {tx.pool.schema}.skill_candidates SET detail=jsonb_set(detail,'{{routing_merge,dependencies}}',"
        "$4::jsonb) WHERE candidate_id=$1 AND revision=$2 AND tree_sha256=$3 AND status='open'",
        item["candidate_id"], item["revision"], item["tree_sha256"], json.dumps(data))


async def enqueue(conn, services, tenant, cfg, item, *, retry=""):
    plan = item["detail"]["routing_merge"]
    anchor = {k: item[k] for k in ("candidate_id", "revision", "tree_sha256")}
    prev = plan.get("dependencies") or {}
    if prev.get("revision") == item["revision"] and prev.get("status") in ("queued", "running"):
        worker_state = await conn.fetchval(
            f"SELECT status FROM {services.tx.pool.schema}.worker_tasks WHERE task_id=$1", prev["job_id"])
        if worker_state not in (None, "failed", "succeeded", "cancelled"):
            return prev["job_id"]
    key = "routing:peers:" + digest([tenant, anchor, retry])
    args = {"anchor": anchor, "connection_id": plan.get("connection_id", "")}
    _, created = await enqueue_command(conn, services, tenant_id=tenant, command_id=key, kind="skill.evolve",
        request=args, payload={**args, "operation": OPERATION, "config": cfg.config, "config_revision": cfg.revision})
    if created:
        await report(conn, services.tx, item, {"job_id": key, "status": "queued", "revision": item["revision"]})
    return key


def apply_edits(bundle, decision):
    edits, reason, status = (decision.get(k) for k in ("edits", "reason", "status"))
    if not isinstance(reason, str) or not reason.strip() or not isinstance(edits, list):
        raise ValueError("缺少判断依据或修订清单")
    if status in ("unchanged", "blocked") and not edits:
        return {}
    if status != "change" or not edits:
        raise ValueError("联动判断和修订清单不一致")
    changes = {}
    for edit in edits:
        if not isinstance(edit, dict):
            raise ValueError("文件修订格式错误")
        path, start, end, quote, replacement = (edit.get(k) for k in ("path", "start", "end", "quote", "replacement"))
        if (not isinstance(path, str) or path not in bundle or type(start) is not int or type(end) is not int
                or start < 1 or end < start or not isinstance(quote, str) or not quote.strip()
                or not isinstance(replacement, str) or "\x00" in replacement):
            raise ValueError("修订必须定位到现有文本原文")
        changes.setdefault(path, []).append((start, end, quote, replacement))
    new = dict(bundle)
    for path, spans in changes.items():
        raw = bundle[path].decode()
        if "\x00" in raw:
            raise ValueError("不接受覆盖二进制文件")
        lines = raw.splitlines(keepends=True)
        last = len(lines) + 1
        for start, end, quote, replacement in sorted(spans, reverse=True):
            if end >= last or quote not in lines[start-1]:
                raise ValueError(f"{path}:{start}-{end} 原文证据不匹配或行号重叠")
            sep = "\r\n" if lines[end-1].endswith("\r\n") else "\n" if lines[end-1].endswith("\n") else ""
            lines[start-1:end] = [replacement.rstrip("\r\n") + sep] if replacement else []
            last = start
        new[path] = "".join(lines).encode()
    if new == bundle:
        raise ValueError("联动补丁没有产生实际改动")
    check_output(new, baseline=bundle)
    return new


def payload_files(bundle):
    files = {}
    for path, data in bundle.items():
        info = describe(path, data)
        if "text" in info:
            info["lines"] = "\n".join(f"{n}: {line}" for n, line in enumerate(info.pop("text").splitlines(), 1))
        files[path] = info
    return files


async def assess(llm, cfg, decision, row, bundle):
    req = {**decision, "peer": row["name"], "files": payload_files(bundle)}
    for _ in range(3):
        try:
            result = await ask(llm, DEPENDENCIES, req, cfg, "dependent_skill")
            new = apply_edits(bundle, result)
            return {"name": row["name"], "status": result["status"], "reason": result["reason"],
                    "files": sorted(p for p in new if new[p] != bundle[p]),
                    "evidence": [{k: e[k] for k in ("path", "start", "end", "quote")} for e in result["edits"]]}, new
        except (ValueError, SkillLibraryError) as exc:
            req["correction"] = str(exc)
    return {"name": row["name"], "status": "blocked", "reason": req["correction"]}, {}


async def parent(conn, tx, payload, job_id):
    anchor = payload["anchor"]
    item = await CandidateRepository(tx).require(conn, anchor["candidate_id"], for_update=True)
    plan = item["detail"].get("routing_merge") or {}
    if (item["status"] != "open" or any(item[k] != v for k, v in anchor.items()) or
            plan.get("connection_id", "") != payload.get("connection_id", "") or
            (plan.get("dependencies") or {}).get("job_id") != job_id):
        raise CandidateStateError("主归并候选已更新，未写入过期联动")
    await check_sources(conn, tx, item)
    return item, plan


async def run(task, services, p):
    tx, tenant, key = services.tx, task.tenant_id, task.task_id
    connection = p.get("connection_id", "")
    repo = CandidateRepository(tx)
    cfg = SkillsModuleConfig(p["config_revision"], p["config"])
    async with tx.tenant_tx(tenant) as conn:
        item, plan = await parent(conn, tx, p, key)
        base_report = {"job_id": key, "revision": item["revision"]}
        merged = await repo.read_bundle(conn, item["candidate_id"])
        excluded = {item["skill_name"], *(r["name"] for r in plan["sources"])}
        peers = [r for r in await catalog(conn, tx, connection) if r["name"] not in excluded]
        usable = [r for r in peers if not r["busy"] and not r.get("reserved_by")]
        bundles, ctx = await read_inputs(conn, tx, usable)
        await report(conn, tx, item, {**base_report, "status": "running", "total": len(peers)})
    inputs = {"decision": {"target": item["skill_name"], "sources": sorted(excluded - {item["skill_name"]}),
                           "reason": plan["reason"]}, "merged_entry": merged["SKILL.md"].decode(),
              "hints": plan.get("external_conflicts", []), "merged_files": sorted(merged)}
    llm = await model_for(services, tenant, cfg.config.get("model")) if usable else None
    results = await asyncio.gather(*(assess(llm, cfg.config, inputs, r, bundles[r["name"]][1]) for r in usable),
                                   return_exceptions=True)
    reports = {r["name"]: {"name": r["name"], "status": "blocked", "reason": "正在验证、参与其他归并或基线不一致"}
               for r in peers if r not in usable}
    patches = {}
    for row, result in zip(usable, results, strict=True):
        n = row["name"]
        if isinstance(result, Exception):
            reports[n] = {"name": n, "status": "blocked", "reason": "模型检查未完成：" + type(result).__name__}
            continue
        assessment, patch = result
        reports[n] = assessment
        if patch:
            patches[n] = patch
    if connection:
        cloud = snapshot(tx)
        for row in usable:
            if row["version"]:
                await cloud.provider.refresh(cloud, row["name"])
    async with tx.tenant_tx(tenant) as conn:
        await services.tasks.require_current(conn, task)
        await lock_inputs(conn, tx, tenant, [*peers, {"name": item["skill_name"]}])
        item, plan = await parent(conn, tx, p, key)
        current = {r["name"]: r for r in await catalog(conn, tx, connection)}
        for n in current.keys() - excluded - reports.keys():
            reports[n] = {"name": n, "status": "blocked", "reason": "检查期间出现新入口，需重新核对"}
        for row in usable:
            n = row["name"]
            if current.get(n) != row:
                reports[n].update(status="blocked", reason="检查期间基线或候选已变化，未覆盖")
                continue
            if n not in patches:
                if reports[n]["status"] == "unchanged" and row["candidate_id"]:
                    draft = await repo.require(conn, row["candidate_id"])
                    origin = draft["detail"].get("routing_dependency") or {}
                    if origin.get("candidate_id") == item["candidate_id"]:
                        reports[n].update(status="compatible_draft", candidate_id=draft["candidate_id"],
                                          revision=draft["revision"])
                continue
            base = bundles[n][0]
            link = {**p["anchor"], "parent_skill": item["skill_name"], "job_id": key,
                    "evidence": reports[n]["evidence"], "reason": reports[n]["reason"]}
            detail = {"routing_dependency": link, "bundle_diff": diff_skill_bundles(base, patches[n]),
                      "generation": {"actor": "evolution", "command_id": key}, "rationale": reports[n]["reason"],
                      "session_ids": sorted(set(ctx[n]["session_ids"]) | set(item["detail"].get("session_ids", [])))}
            if connection:
                detail.update(baseline_identity=ma_identity(row), baseline_bundle=encode_bundle_payload(base))
            try:
                async with conn.transaction():
                    child = await repo.create(conn, tenant_id=tenant, skill_name=n, base_version=row["version"],
                                              proposed_action="update" if row["version"] else "create",
                                              bundle=patches[n], detail=detail, limits=cfg.bundle_limits)
            except SkillLibraryError as exc:
                reports[n].update(status="blocked", reason=str(exc))
                continue
            reports[n].update(status="staged", candidate_id=child["candidate_id"], revision=child["revision"])
        data = {**base_report, "status": "partial" if any(r["status"] == "blocked" for r in reports.values())
                else "completed", "peers": [reports[k] for k in sorted(reports)]}
        await report(conn, tx, item, data)
        return await finish(conn, services, task, data)
