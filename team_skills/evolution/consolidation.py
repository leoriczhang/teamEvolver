"""Review a team routing catalog and stage a semantic merge. No retirement before publication."""
import json

from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.commands import enqueue_command
from team_skills.config import SkillsModuleConfig
from team_skills.evolution.agent.contract import extract_json_object
from team_skills.evolution.kernel.bundle_changes import select_editable_files
from team_skills.evolution.kernel.helpers import parse_skill_content
from team_skills.evolution.repository import EvolutionRepository, digest, lock_key
from team_skills.library.bundle import diff_skill_bundles
from team_skills.library.render import build_skill_md
from team_skills.library.repository import SkillLibraryRepository, validate_skill_name
from team_skills.library.store import snapshot
from team_skills.prompt_studio.blacklist import inject
from teamEvolver.evidence import bounded_evidence
from teamEvolver.prompts.skills import routing
from teamEvolver.prompts.skills.blacklist import DEFAULT
from teamEvolver.runtime import HandlerResult
from teamEvolver.security.sensitive_audit import redact_text

OPERATION = "routing_consolidation"


async def catalog(conn, tx):
    """One entry per distributable team route, including its current draft if present."""
    schema = tx.pool.schema
    rows = await conn.fetch(
        f"WITH heads AS (SELECT * FROM {schema}.skills WHERE NOT deleted AND current_version>0), "
        f"drafts AS (SELECT * FROM {schema}.skill_candidates WHERE status IN ('open','validating')) "
        "SELECT coalesce(h.name,d.skill_name) AS name,coalesce(h.current_version,0) AS version,"
        "coalesce(h.tree_sha256,'') AS head_tree,coalesce(d.candidate_id,'') AS candidate_id,"
        "coalesce(d.revision,0) AS revision,coalesce(d.tree_sha256,'') AS draft_tree,"
        "coalesce(h.description,d.detail->>'rationale','') AS description, "
        "coalesce(d.status='validating' OR d.detail ? 'routing_merge' OR "
        "d.base_version<>coalesce(h.current_version,0),false) AS busy,"
        "coalesce(d.detail#>'{routing_merge,sources}','[]'::jsonb) AS reserved "
        "FROM heads h FULL JOIN drafts d ON (h.tenant_id,h.name)=(d.tenant_id,d.skill_name) "
        "WHERE NOT coalesce(d.detail->'baseline_identity'->>'backend'='managed-agents' "
        "OR jsonb_typeof(d.detail->'publication_target')='object' "
        "OR jsonb_path_exists(d.detail,'$.execution_provenance[*] ? (@.type == \"managed-agents\")'), false) "
        "ORDER BY name"
    )
    cloud = snapshot(tx)
    entries = [dict(r) for r in rows if not cloud or not (
        cloud.managed(r["name"]) or r["name"] in cloud.ambiguous or (not r["version"] and cloud.connections)
    )]
    indexed = {row["name"]: row for row in entries}
    for entry in entries:
        reserved = entry.pop("reserved")
        for source in json.loads(reserved) if isinstance(reserved, str) else reserved:
            if source["name"] in indexed:
                indexed[source["name"]]["reserved_by"] = entry["name"]
    return entries


def select(rows, target, sources):
    if (not isinstance(target, str) or not isinstance(sources, list) or not sources
            or not all(isinstance(s, str) for s in sources) or len(set(sources)) != len(sources)
            or target in sources):
        raise CandidateStateError("请选择不同的保留入口与归入入口")
    validate_skill_name(target)
    index = {r["name"]: r for r in rows}
    if target not in index and len(sources) >= 2:
        index[target] = {"name": target, "version": 0, "head_tree": "", "candidate_id": "", "revision": 0,
                         "draft_tree": "", "description": "", "busy": False}
    names = [target, *sources]
    if any(n not in index or index[n]["busy"] or index[n].get("reserved_by") for n in names):
        raise CandidateStateError("所选团队 Skill 已变化或正在处理，请刷新")
    return [index[n] for n in names]


async def schedule_review(conn, services, tenant, config):
    rows = await catalog(conn, services.tx)
    if len([r for r in rows if not r["busy"] and not r.get("reserved_by")]) < 2:
        return {"state": "insufficient_sessions"}
    key = "routing:auto:" + digest([rows, config.revision])
    status = await conn.fetchval(
        f"SELECT status FROM {services.tx.pool.schema}.worker_tasks WHERE task_id=$1", key)
    if status is not None:
        return {"state": ("catalog_reviewed" if status == "succeeded" else
                          "catalog_review_failed" if status in {"failed", "cancelled"} else "catalog_review_active"),
                "existing_job_id": key}
    return await enqueue(conn, services, tenant, config, key, rows, {}, "scheduler")


async def enqueue(conn, services, tenant, config, key, rows, selection, actor):
    request = {"catalog": rows, "selection": selection, "actor": actor}
    command, _ = await enqueue_command(conn, services, tenant_id=tenant, command_id=key, kind="skill.evolve",
        request=request, payload={**request, "operation": OPERATION, "config": config.config,
                                  "config_revision": config.revision})
    return {"state": "enqueued", "job_id": command["command_id"]}


async def read_inputs(conn, tx, rows):
    lib, repo = SkillLibraryRepository(tx), CandidateRepository(tx)
    bundles, contexts = {}, {}
    for row in rows:
        name = row["name"]
        detail = {}
        if row["busy"]:
            continue
        if row["version"]:
            base = await lib.read_version_bundle(conn, name, row["version"], local=True)
            published = await repo.published_for_head(conn, {"name": name, "version": row["version"]})
            if published:
                detail = published["detail"]
        else:
            base = {}
        candidate = await repo.require(conn, row["candidate_id"]) if row["candidate_id"] else None
        body = await repo.read_bundle(conn, row["candidate_id"]) if candidate else base
        bundles[name] = (base, body)
        source_ids = set()
        for d in [detail, candidate["detail"] if candidate else {}]:
            source_ids.update(d.get("session_ids") or [])
            for claim in (d.get("evidence_classification") or {}).get("team_skill") or []:
                if isinstance(claim, dict):
                    source_ids.update(claim.get("supporting_session_ids") or [])
        # Use original user turns already retained with evolution evidence, never generated replay queries.
        evidence = await conn.fetch(
            f"SELECT DISTINCT ON (session_id) session_id,projection->'_sop_turns' AS turns, "
            "projection->>'_independent_session_id' AS conversation,projection->>'_summary' AS summary "
            f"FROM {tx.pool.schema}.skill_evidence WHERE session_id=ANY($1::text[]) "
            "AND jsonb_typeof(projection->'_sop_turns')='array' ORDER BY session_id,captured_at DESC",
            sorted(source_ids))
        queries = {}
        origins = []
        for e in evidence:
            origins.append({"session_id": e["session_id"], "conversation": e["conversation"],
                            "outcome": redact_text(e["summary"] or "")[0][:1500]})
            for turn in json.loads(e["turns"]) if isinstance(e["turns"], str) else e["turns"]:
                if turn.get("text"):
                    queries[f"{e['session_id']}:{turn['turn']}"] = redact_text(turn["text"])[0]
        contexts[name] = {"name": name, "entry": body["SKILL.md"].decode(), "session_ids": sorted(source_ids),
                          "queries": queries, "origins": origins, "files": sorted(body)}
    return bundles, contexts


async def ask(llm, prompt, data, cfg, stage):
    from team_skills.prompt_studio.catalog import stage_call_options
    from teamEvolver.observability.langfuse import private_trace_content
    with private_trace_content(True):
        raw = await llm.chat([{"role": "system", "content": inject("merge", prompt, cfg, DEFAULT)},
                              {"role": "user", "content": json.dumps(data, ensure_ascii=False)}],
                             **stage_call_options("merge"), trace_name=f"team_skills.routing.{stage}")
    result = json.loads(extract_json_object(raw or "") or "null")
    if not isinstance(result, dict):
        raise ValueError("归并模型没有返回有效结果")
    return result


async def review_catalog(llm, contexts, history, cfg):
    from team_skills.prompt_studio.catalog import stage_call_options
    # Compact large inputs per route so a large library does not silently lose its tail or invent route IDs.
    overview = {"skills": {name: await bounded_evidence(llm, evidence, call_options=stage_call_options("merge"),
                                                        trace_name="team_skills.routing.evidence")
                           for name, evidence in contexts.items()}, "confirmed": history}
    selection = await ask(llm, routing.REVIEW, overview, cfg, "review")
    covered = {selection.get("target"), *(selection.get("sources") or [])}
    if contexts.keys() - covered and len(contexts) > 2:
        selection = await ask(llm, routing.COVERAGE, {**overview, "proposal": selection}, cfg, "coverage")
        remaining = selection.get("remaining")
        unrelated = contexts.keys() - {selection.get("target"), *(selection.get("sources") or [])}
        if unrelated and (not isinstance(remaining, dict) or any(not remaining.get(n) for n in unrelated)):
            raise ValueError("归并复核没有解释其余入口的独立用途")
    return selection


def check_routes(value, queries, before, after):
    routes = value.get("routes")
    if not isinstance(routes, list) or len(routes) != len(queries) or any(
        not isinstance(r, dict) or not isinstance(r.get("id"), str) or r["id"] not in queries
        or any(k not in r or (r[k] is not None and r[k] not in allowed)
               for k, allowed in (("before", before), ("after", after))) for r in routes
    ) or len({r["id"] for r in routes}) != len(queries):
        raise ValueError("路由核查未覆盖同一批真实问题")
    return [{**r, "query": queries[r["id"]]} for r in routes]


def compose_bundle(target, selected, bundles, written):
    original = (bundles.get(target) or next(bundles[n] for n in selected if n in bundles))[1]
    skill = parse_skill_content(target, original["SKILL.md"].decode())
    if not all(isinstance(written.get(k), str) and written[k].strip() for k in ("description", "content")):
        raise ValueError("归并结果缺少触发说明或正文")
    output = {"SKILL.md": build_skill_md({**skill, **{k: written[k] for k in ("description", "content")}}).encode()}
    for name in selected:
        if name not in bundles:
            continue
        for path, blob in bundles[name][1].items():
            if path == "SKILL.md":
                continue
            if path in output and output[path] != blob:
                raise CandidateStateError(f"归并输入存在同路径不同内容：{path}；请先处理冲突")
            output[path] = blob
    return output


async def run(task, services, p):
    from team_skills.evolution.model import model_for
    tx, tenant = services.tx, task.tenant_id
    cfg = SkillsModuleConfig(p["config_revision"], p["config"])
    selection = p["selection"]
    async with tx.tenant_tx(tenant) as conn:
        rows = await catalog(conn, tx)
        stale = rows != p["catalog"]
        if selection and stale:
            target, sources = selection["target"], selection["sources"]
            stale = select(rows, target, sources) != select(p["catalog"], target, sources)
        if stale:
            return await finish(conn, services, task, {"status": "stale", "reason": "归并目录已更新"})
        usable = [r for r in rows if not r["busy"] and not r.get("reserved_by")]
        # Compare with other active routes as counterexamples even for a manual selection.
        bundles, contexts = await read_inputs(conn, tx, usable)
        history = await SkillLibraryRepository(tx).routing_history(conn)
    llm = await model_for(services, tenant, p["config"].get("model"))
    if not selection:
        selection = await review_catalog(llm, contexts, history, p["config"])
        if selection.get("sources") == []:
            async with tx.tenant_tx(tenant) as conn:
                return await finish(conn, services, task, {"status": "no_merge", "reason": selection.get("reason")})
    picked = select(rows, selection.get("target"), selection.get("sources"))
    if not isinstance(selection.get("reason"), str) or not selection["reason"].strip():
        raise CandidateStateError("归并需要说明共同任务及理由")
    names = [i["name"] for i in picked]
    target = names[0]
    new_target = target not in contexts
    cloud = snapshot(tx)
    if new_target and cloud and cloud.connections:
        raise CandidateStateError("新入口会被发布到 MA，请选择现有团队入口")
    inputs = []
    for n in names:
        if n not in contexts:
            continue
        base, draft = bundles[n]
        inputs.append({**contexts[n],
                       **({"published_entry": base["SKILL.md"].decode()} if base and base != draft else {}),
                       "references": select_editable_files(draft, extensions=["md"],
                           max_file_bytes=cfg.get("bundle_edit_max_bytes"),
                           max_prompt_bytes=cfg.get("bundle_prompt_max_bytes"))})
    written = await ask(llm, routing.COMPOSE, {"decision": selection, "inputs": inputs}, p["config"], "compose")
    output = compose_bundle(target, names, bundles, written)
    excluded = written.get("excluded", [])
    if not isinstance(excluded, list) or not all(isinstance(x, str) for x in excluded):
        raise ValueError("未并入内容必须为文本列表")
    before = {r["name"]: r["description"] for r in rows if r["version"]}
    after = {n: d for n, d in before.items() if n not in names[1:]} | {target: written["description"]}
    queries = {k: v for c in contexts.values() for k, v in c["queries"].items()}
    checks = []
    keys = list(queries)
    for start in range(0, len(keys), 12):
        part = {k: queries[k] for k in keys[start:start + 12]}
        verdict = await ask(llm, routing.ROUTE, {"queries": part, "before": before, "after": after},
                            p["config"], "route_check")
        checks.extend(check_routes(verdict, part, before, after))
    plan = {"target": target, "sources": picked[1:], "reason": selection["reason"], "requested_by": p["actor"],
            "excluded": excluded, "route_checks": checks, "command_id": task.task_id,
            "remaining": selection.get("remaining") or {}}
    ids = sorted({sid for n in names if n in contexts for sid in contexts[n]["session_ids"]})
    async with tx.tenant_tx(tenant) as conn:
        await services.tasks.require_current(conn, task)
        await lock_inputs(conn, tx, tenant, picked)
        if new_target and await SkillLibraryRepository(tx).get_skill(conn, target, include_deleted=True):
            raise CandidateStateError("入口名称已有版本历史，请选择其他名称")
        if select(await catalog(conn, tx), target, names[1:]) != picked:
            raise CandidateStateError("归并生成期间输入发生变化，请刷新后重试")
        item = await CandidateRepository(tx).create(conn, tenant_id=tenant, skill_name=target, bundle=output,
            limits=cfg.bundle_limits, base_version=picked[0]["version"],
            proposed_action="update" if picked[0]["version"] else "create",
            detail={"routing_merge": plan, "session_ids": ids,
                    "rationale": f"将 {', '.join(names[1:])} 归入 {target}：{selection['reason']}",
                    "bundle_diff": diff_skill_bundles(bundles.get(target, ({}, {}))[0], output),
                    "generation": {"actor": "evolution", "command_id": task.task_id}})
        return await finish(conn, services, task, {"status": "candidate", "candidate_id": item["candidate_id"]})


async def lock_inputs(conn, tx, tenant, rows):
    lib = SkillLibraryRepository(tx)
    for name in sorted({r["name"] for r in rows}):
        await lib.lock_evolution_head(conn, name)
        await lock_key(conn, tenant, f"candidate-skill:{name}")


async def finish(conn, services, task, result):
    await services.tasks.require_current(conn, task)
    await EvolutionRepository(services.tx).finish(conn, task.task_id, result)
    return HandlerResult.succeed(task.task_id)


async def check_sources(conn, tx, item):
    plan = item["detail"]["routing_merge"]
    target, sources = item["skill_name"], plan["sources"]
    current = {r["name"]: r for r in await catalog(conn, tx)}
    if not current.get(target) or any(current.get(r["name"]) != {**r, "reserved_by": target} for r in sources):
        raise CandidateStateError("归并来源版本已变化，未发布或撤下任何入口")


async def retire_sources(conn, tx, tenant, item, actor, mutation_id):
    plan = item["detail"]["routing_merge"]
    target, sources = item["skill_name"], plan["sources"]
    lib, repo = SkillLibraryRepository(tx), CandidateRepository(tx)
    await lock_inputs(conn, tx, tenant, sources)
    await check_sources(conn, tx, item)
    for r in sources:
        if r["candidate_id"]:
            await repo.transition(conn, tenant_id=tenant, candidate_id=r["candidate_id"], to_status="archived",
                expected_revision=r["revision"], actor=actor, reason=plan["reason"],
                decision={"status": "merged", "merged_into": item["candidate_id"], "target": target})
        if r["version"]:
            await lib.commit_delete(conn, tenant_id=tenant, name=r["name"], mutation_id=mutation_id + ":" + r["name"],
                actor=actor, source="skill-consolidation",
                metadata={"target": target, "candidate_id": item["candidate_id"]})
    return {"target": target, "sources": [r["name"] for r in sources], "reason": plan["reason"]}
