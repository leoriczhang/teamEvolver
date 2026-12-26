"""Review a team routing catalog and stage a semantic merge. No retirement before publication."""
import json

from team_ma.queries import team_catalog_ownership
from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.commands import enqueue_command
from team_skills.config import SkillsModuleConfig
from team_skills.evolution.agent.contract import extract_json_object
from team_skills.evolution.kernel.helpers import parse_skill_content
from team_skills.evolution.merge_bundle import compose_project, describe, inventory
from team_skills.evolution.repository import EvolutionRepository, digest, lock_key
from team_skills.library.bundle import diff_skill_bundles, encode_bundle_payload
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


async def catalog(conn, tx, connection_id=""):
    """One entry per distributable team route, including its current draft if present."""
    cloud = snapshot(tx)
    if connection_id:
        return await ma_catalog(conn, tx, cloud, connection_id)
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
    if not rows:
        return []
    connected, managed = await team_catalog_ownership(conn, tx, [r["name"] for r in rows])
    entries = [dict(r) for r in rows if r["name"] not in managed and (r["version"] or not connected)]
    return reserve(entries)


def reserve(entries):
    indexed = {row["name"]: row for row in entries}
    for entry in entries:
        reserved = entry.pop("reserved")
        for source in json.loads(reserved) if isinstance(reserved, str) else reserved:
            if source["name"] in indexed:
                indexed[source["name"]]["reserved_by"] = entry["name"]
    return entries


def ma_identity(row):
    return {"backend": "managed-agents", "connection_id": row["connection_id"], "skill_id": row["skill_id"],
            "version": row["version"]}


def _matches_draft(draft, head):
    identity = draft["detail"].get("baseline_identity") or {}
    return all(identity.get(k) == v for k, v in ma_identity(head).items() if k != "version")


async def ma_catalog(conn, tx, cloud, connection_id):
    if not cloud or cloud.selected != connection_id or not any(
        c["connection_id"] == connection_id and c["enabled"] for c in cloud.connections
    ):
        raise CandidateStateError("请选择一个已启用的方舟 MA 连接")
    repo, entries = CandidateRepository(tx), []
    for name, head in sorted(cloud.heads.items()):
        record = cloud.bindings[name]["record"]
        agents = sorted(set(record.get("agents") or []))
        if not agents:
            continue
        floating = set(record.get("latest_agents") or ())
        pins = {a: None if a in floating else str((record.get("bound_versions") or {}).get(a)
                                                 or record.get("bound_version") or head["version"]) for a in agents}
        draft = await repo.live_for_skill(conn, name, for_update=False)
        matches = draft and _matches_draft(draft, head)
        detail = draft["detail"] if matches else {}
        entries.append({
            "name": name, "version": head["version"], "head_tree": head["tree_sha256"],
            "description": head["description"], "skill_id": head["skill_id"], "connection_id": connection_id,
            "member_versions": pins, "candidate_id": draft["candidate_id"] if matches else "",
            "revision": draft["revision"] if matches else 0, "draft_tree": draft["tree_sha256"] if matches else "",
            "busy": bool(draft and (not matches or draft["status"] != "open" or "routing_merge" in detail
                                    or draft["base_version"] != head["version"])),
            "reserved": (detail.get("routing_merge") or {}).get("sources") or [],
        })
    # A new destination has no MA resource until publication. It already owns its sources.
    for r in await conn.fetch(
        f"SELECT skill_name,candidate_id,revision,tree_sha256,detail->'routing_merge' plan "
        f"FROM {tx.pool.schema}.skill_candidates WHERE status IN ('open','validating') AND base_version=0 "
        "AND detail#>>'{routing_merge,connection_id}'=$1", connection_id,
    ):
        if not any(e["name"] == r["skill_name"] for e in entries):
            plan = json.loads(r["plan"]) if isinstance(r["plan"], str) else r["plan"]
            entries.append({**plan["target_ref"], "busy": True, "candidate_id": r["candidate_id"],
                            "revision": r["revision"], "draft_tree": r["tree_sha256"], "reserved": plan["sources"]})
    return reserve(entries)


def select(rows, target, sources, *, can_create=True):
    if (not isinstance(target, str) or not isinstance(sources, list) or not sources
            or not all(isinstance(s, str) for s in sources) or len(set(sources)) != len(sources)
            or target in sources):
        raise CandidateStateError("请选择不同的保留入口与归入入口")
    validate_skill_name(target)
    index = {r["name"]: r for r in rows}
    if target not in index and not can_create:
        raise CandidateStateError("请选择已有的 Skill 作为保留入口")
    if target not in index and len(sources) >= 2:
        index[target] = {"name": target, "version": 0, "head_tree": "", "candidate_id": "", "revision": 0,
                         "draft_tree": "", "description": "", "busy": False}
        if rows and rows[0].get("connection_id"):
            index[target].update(connection_id=rows[0]["connection_id"], skill_id="", member_versions={})
    names = [target, *sources]
    if any(n not in index or index[n]["busy"] or index[n].get("reserved_by") for n in names):
        raise CandidateStateError("所选 Skill 已变化或正在处理，请刷新")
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


async def enqueue(conn, services, tenant, config, key, rows, selection, actor, *, connection_id=""):
    request = {"catalog": rows, "selection": selection, "actor": actor}
    if connection_id:
        request["connection_id"] = connection_id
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
            native = bool(row.get("connection_id"))
            base = await lib.read_version_bundle(conn, name, row["version"], local=not native)
            identity = ma_identity(row) if native else {"version": row["version"]}
            published = await repo.published_for_head(conn, {"name": name, **identity})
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
                          "queries": queries, "origins": origins, "files": sorted(body),
                          "execution_provenance": [p for d in [detail, candidate["detail"] if candidate else {}]
                                                   for p in d.get("execution_provenance", [])]}
    return bundles, contexts


def rejected_direction(rejected, target, sources, *, target_exists):
    """Return the previously rejected direction a new automatic selection repeats."""
    proposed = set(sources) | ({target} if target_exists else set())
    return next((item for item in rejected
                 if ({item["target"], *item["sources"]} if item.get("proposed_action") == "update"
                     else set(item["sources"])) <= proposed), None)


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


async def review_catalog(llm, contexts, history, cfg, *, allow_new=True, rejected=None):
    from team_skills.prompt_studio.catalog import stage_call_options
    # Compact large inputs per route so a large library does not silently lose its tail or invent route IDs.
    overview = {"skills": {name: await bounded_evidence(llm, evidence, call_options=stage_call_options("merge"),
                                                        trace_name="team_skills.routing.evidence")
                           for name, evidence in contexts.items()}, "confirmed": history,
                "rejected": rejected or [], "allow_new_name": bool(allow_new)}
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


async def project_build(llm, names, bundles, contexts, selection, cfg):
    _, files = inventory(names, bundles)
    inputs = []
    for n in names:
        if n not in contexts:
            continue
        base, draft = bundles[n]
        inputs.append({"name": n, "entry": contexts[n]["entry"],
                       "published_files_changed_in_draft": {p: describe(p, b) for p, b in base.items()
                                                            if draft.get(p) != b},
                       "files": [r for key, r in files.items() if key.startswith(n + "/")]})
    request = {"decision": selection, "inputs": inputs,
               "external_callers": {n: [line for line in c["entry"].splitlines()
                                        if any(k in line for k in names)]
                                    for n, c in contexts.items() if n not in names}}
    for attempt in range(3):
        written = await ask(llm, routing.COMPOSE, request, cfg, "compose")
        try:
            output, audit = compose_project(names[0], names, bundles, written)
            for k in ("external_conflicts", "excluded"):
                if not isinstance(written.get(k, []), list) or not all(isinstance(x, str) for x in written.get(k, [])):
                    raise CandidateStateError(f"{k} 须为字符串列表")
            return output, written, audit
        except (ValueError, CandidateStateError) as exc:
            if attempt == 2:
                raise CandidateStateError(str(exc)) from exc
            request["correction"] = str(exc)


async def rebuild_inputs(conn, tx, rows, selection, connection):
    """Only unlock the selected candidate and the sources it already reserves, for this revision."""
    anchor = selection.get("rebuild")
    if not anchor:
        return rows
    live = await CandidateRepository(tx).require(conn, anchor["candidate_id"])
    plan = live["detail"].get("routing_merge") or {}
    if (live["status"] != "open" or live["revision"] != anchor["revision"]
            or live["tree_sha256"] != anchor["tree_sha256"] or live["skill_name"] != selection["target"]
            or plan.get("connection_id", "") != connection or plan.get("reason") != selection["reason"]
            or [r["name"] for r in plan["sources"]] != selection["sources"]):
        raise CandidateStateError("归并候选或来源已变化，请刷新后重试")
    await check_sources(conn, tx, live)
    return [{**r, "busy": False} if r["candidate_id"] == live["candidate_id"] else
            {k: v for k, v in r.items() if k != "reserved_by"} if r.get("reserved_by") == live["skill_name"]
            else r for r in rows]


async def run(task, services, p):
    from team_skills.evolution.model import model_for
    tx, tenant = services.tx, task.tenant_id
    cfg = SkillsModuleConfig(p["config_revision"], p["config"])
    selection = p["selection"]
    connection_id = p.get("connection_id", "")
    async with tx.tenant_tx(tenant) as conn:
        rows = await catalog(conn, tx, connection_id)
        rows = await rebuild_inputs(conn, tx, rows, selection, connection_id)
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
        rejected = await CandidateRepository(tx).rejected_routing_directions(conn)
    llm = await model_for(services, tenant, p["config"].get("model"))
    cloud = snapshot(tx)
    allow_new = not (cloud and cloud.connections and not connection_id)
    auto_selection = not selection
    if auto_selection:
        selection = await review_catalog(llm, contexts, history, p["config"], allow_new=allow_new,
                                         rejected=rejected)
        if selection.get("sources") == []:
            async with tx.tenant_tx(tenant) as conn:
                return await finish(conn, services, task, {"status": "no_merge", "reason": selection.get("reason")})
    picked = select(rows, selection.get("target"), selection.get("sources"))
    if not isinstance(selection.get("reason"), str) or not selection["reason"].strip():
        raise CandidateStateError("归并需要说明共同任务及理由")
    if auto_selection:
        blocked = rejected_direction(rejected, picked[0]["name"], [item["name"] for item in picked[1:]],
                                     target_exists=picked[0]["name"] in contexts)
        if blocked:
            feedback = blocked.get("rejection") or {}
            reason = feedback.get("reason") if isinstance(feedback, dict) else str(feedback)
            async with tx.tenant_tx(tenant) as conn:
                return await finish(conn, services, task, {
                    "status": "no_merge",
                    "reason": f"团队已驳回该归并方向（{blocked['target']} ← "
                              f"{', '.join(blocked['sources'])}），未生成新候选"
                              + (f"：{reason}" if reason else ""),
                })
    names = [i["name"] for i in picked]
    target = names[0]
    new_target = target not in contexts
    if new_target and not allow_new:
        raise CandidateStateError("新入口会被发布到 MA，请选择现有团队入口")
    output, written, audit = await project_build(llm, names, bundles, contexts, selection, p["config"])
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
            "remaining": selection.get("remaining") or {}, "file_plan": audit,
            "external_conflicts": written.get("external_conflicts", [])}
    if anchor := selection.get("rebuild"):
        plan["rebuilt_from"] = anchor
    ids = sorted({sid for n in names if n in contexts for sid in contexts[n]["session_ids"]})
    native_detail = {}
    if connection_id:
        plan.update(connection_id=connection_id, target_ref=picked[0])
        provenance = {digest(p): p for n in names if n in contexts for p in contexts[n]["execution_provenance"]}
        native_detail = {**({"publication_target": {"connection_id": connection_id}} if not picked[0]["version"] else
                            {"baseline_identity": ma_identity(picked[0])}),
                         "baseline_bundle": encode_bundle_payload(bundles.get(target, ({}, {}))[0]),
                         "execution_provenance": list(provenance.values()), "change_selection": {},
                         "selected_methodology_ids": [], "replay_cases": [], "file_changes": [],
                         "manual_reprocess": {}}
        for name in names[int(not picked[0]["version"]):]:
            await cloud.provider.refresh(cloud, name)
    async with tx.tenant_tx(tenant) as conn:
        await services.tasks.require_current(conn, task)
        await lock_inputs(conn, tx, tenant, picked)
        if new_target and (await SkillLibraryRepository(tx).get_skill(conn, target, include_deleted=True)
                           or await CandidateRepository(tx).live_for_skill(conn, target)
                           or (connection_id and cloud.managed(target))):
            raise CandidateStateError("入口名称已有版本历史，请选择其他名称")
        current = await rebuild_inputs(conn, tx, await catalog(conn, tx, connection_id), selection, connection_id)
        if select(current, target, names[1:]) != picked:
            raise CandidateStateError("归并生成期间输入发生变化，请刷新后重试")
        item = await CandidateRepository(tx).create(conn, tenant_id=tenant, skill_name=target, bundle=output,
            limits=cfg.bundle_limits, base_version=picked[0]["version"],
            proposed_action="update" if picked[0]["version"] else "create",
            detail={**native_detail, "routing_merge": plan, "session_ids": ids,
                    "rationale": f"将 {', '.join(names[1:])} 归入 {target}：{selection['reason']}",
                    "bundle_diff": diff_skill_bundles(bundles.get(target, ({}, {}))[0], output),
                    "generation": {"actor": "evolution", "command_id": task.task_id}})
        from team_skills.evolution.merge_dependencies import enqueue as enqueue_dependencies
        await enqueue_dependencies(conn, services, tenant, cfg, item)
        return await finish(conn, services, task, {"status": "candidate", "candidate_id": item["candidate_id"]})


async def lock_inputs(conn, tx, tenant, rows):
    lib = SkillLibraryRepository(tx)
    for name in sorted({r["name"] for r in rows}):
        await lib.lock_evolution_head(conn, name)
        await lock_key(conn, tenant, f"candidate-skill:{name}")


async def rename_candidate(conn, tx, tenant, connection, candidate_id, revision, target, actor, limits):
    """Move reviewed merge bytes to a new proposal, preserving every live resource."""
    validate_skill_name(target)
    connection = connection or ""
    repo, cloud = CandidateRepository(tx), snapshot(tx)
    original = await repo.require(conn, candidate_id)
    plan = original["detail"].get("routing_merge") or {}
    if (plan.get("connection_id", "") != connection
            or (connection and (not cloud or cloud.selected != connection))
            or target in [original["skill_name"], *(r["name"] for r in plan.get("sources", []))]):
        raise CandidateStateError("请选择当前归并候选，并使用尚未占用的新名称")
    rows = await catalog(conn, tx, connection)
    anchor = next((r for r in rows if r["name"] == original["skill_name"]), None) or plan.get("target_ref")
    await lock_inputs(conn, tx, tenant, [*([anchor] if anchor else []), *plan["sources"], {"name": target}])
    original = await repo.require(conn, candidate_id, for_update=True)
    if original["revision"] != revision or original["status"] != "open":
        raise CandidateStateError("候选已变化，请重新打开后更名")
    await check_sources(conn, tx, original)
    if ((connection and cloud and cloud.managed(target)) or await repo.live_for_skill(conn, target)
            or await SkillLibraryRepository(tx).get_skill(conn, target, include_deleted=True)):
        raise CandidateStateError("新名称已被占用，请使用其他名称")
    bundle = await repo.read_bundle(conn, candidate_id)
    skill = parse_skill_content(target, bundle["SKILL.md"].decode())
    bundle["SKILL.md"] = build_skill_md(skill).encode()
    await repo.transition(conn, tenant_id=tenant, candidate_id=candidate_id, to_status="archived", actor=actor,
                          expected_revision=revision, reason=f"归并候选更名为 {target}，未发布")
    names = [r["name"] for r in plan["sources"]]
    if anchor and anchor.get("version"):
        names.insert(0, original["skill_name"])
    current = await catalog(conn, tx, connection)
    if target not in {r["name"] for r in current} and len(names) < 2:
        raise CandidateStateError("使用新名称至少需要两个归并来源")
    picked = select(current, target, names)
    updated = {**plan, "target": target, "sources": picked[1:], "route_checks": [],
               "renamed_from": original["skill_name"], "previous_candidate_id": candidate_id}
    updated.pop("dependencies", None)
    detail = original["detail"]
    payload = {"routing_merge": updated, "execution_provenance": detail.get("execution_provenance", []),
               "session_ids": detail.get("session_ids", []), "rationale": plan["reason"],
               "bundle_diff": diff_skill_bundles({}, bundle), "generation": detail.get("generation", {})}
    if connection:
        updated["target_ref"] = picked[0]
        payload.update({"publication_target": {"connection_id": connection}, "change_selection": {},
                        "file_changes": [], "replay_cases": [], "selected_methodology_ids": []})
    return await repo.create(conn, tenant_id=tenant, skill_name=target, bundle=bundle, limits=limits,
                             proposed_action="create", base_version=0, actor=actor, detail=payload)


async def finish(conn, services, task, result):
    await services.tasks.require_current(conn, task)
    await EvolutionRepository(services.tx).finish(conn, task.task_id, result)
    return HandlerResult.succeed(task.task_id)


async def check_sources(conn, tx, item):
    plan = item["detail"]["routing_merge"]
    target, sources = item["skill_name"], plan["sources"]
    current = {r["name"]: r for r in await catalog(conn, tx, plan.get("connection_id", ""))}
    if not current.get(target) or any(current.get(r["name"]) != {**r, "reserved_by": target} for r in sources):
        raise CandidateStateError("归并来源版本已变化，未发布或撤下任何入口")
    if base := plan.get("target_ref"):
        if any(current[target][key] != base[key] for key in ("skill_id", "version", "head_tree", "member_versions")):
            raise CandidateStateError("保留入口的方舟版本或挂载已变化，请重新生成归并候选")


async def retire_sources(conn, tx, tenant, item, actor, mutation_id):
    plan = item["detail"]["routing_merge"]
    target, sources = item["skill_name"], plan["sources"]
    lib = SkillLibraryRepository(tx)
    await lock_inputs(conn, tx, tenant, sources)
    await check_sources(conn, tx, item)
    await archive_sources(conn, tx, tenant, item, actor)
    for r in sources:
        if r["version"]:
            await lib.commit_delete(conn, tenant_id=tenant, name=r["name"], mutation_id=mutation_id + ":" + r["name"],
                actor=actor, source="skill-consolidation",
                metadata={"target": target, "candidate_id": item["candidate_id"]})
    return {"target": target, "sources": [r["name"] for r in sources], "reason": plan["reason"]}


async def check_source_drafts(conn, tx, plan, tenant_id):
    repo = CandidateRepository(tx)
    for row in sorted(plan["sources"], key=lambda item: item["name"]):
        await lock_key(conn, tenant_id, f"candidate-skill:{row['name']}")
        live = await repo.live_for_skill(conn, row["name"])
        if (live is None and row["candidate_id"] or live and (
            live["candidate_id"] != row["candidate_id"] or live["revision"] != row["revision"]
            or live["status"] != "open"
        )):
            raise CandidateStateError("归并来源候选已变化，请重新生成归并候选")


async def archive_sources(conn, tx, tenant, item, actor):
    plan = item["detail"]["routing_merge"]
    repo = CandidateRepository(tx)
    for row in plan["sources"]:
        if row["candidate_id"]:
            await repo.transition(conn, tenant_id=tenant, candidate_id=row["candidate_id"], to_status="archived",
                expected_revision=row["revision"], actor=actor, reason=plan["reason"],
                decision={"status": "merged", "merged_into": item["candidate_id"], "target": item["skill_name"]})
