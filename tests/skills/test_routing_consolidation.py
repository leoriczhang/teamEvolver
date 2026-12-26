import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.config import BundleLimits, load_skills_config
from team_skills.evolution import consolidation as merge
from team_skills.evolution.agent.runner import _task_boundary
from team_skills.evolution.agent.tools import ToolContext
from team_skills.evolution.candidate_pipeline import publish_candidate
from team_skills.evolution.repository import EvolutionRepository
from team_skills.library.repository import SkillLibraryRepository
from teamEvolver.config_runtime import ConfigRepository
from teamEvolver.runtime.repository import WorkerTaskRepository
from tests.support.app import H, _login, _pod
from tests.support.postgres import _run
from tests.support.skills import _skill_md


def test_new_route_requires_a_read_task_and_comparison_with_the_published_alternative():
    ctx = ToolContext(stage="create_skill", existing_skill_names=["delivery"], read_session_ids=["s1"],
                      sessions=[{"session_id": "s1", "turns": [{"prompt_text": "Provision a new integration"}]}])
    boundary = dict(trigger="provision a new integration", deliverable="working integration",
                    acceptance="read back a real transaction", why_separate="distinct end result",
                    closest_skill="delivery", evidence_session_ids=["s1"], task_quote="Provision a new integration")
    assert _task_boundary({}, ctx)
    assert _task_boundary({"task_boundary": boundary}, ctx)
    ctx.read_library_names.add("delivery")
    assert not _task_boundary({"task_boundary": boundary}, ctx)
    assert _task_boundary({"task_boundary": boundary | {"evidence_session_ids": ["not-read"]}}, ctx)
    assert _task_boundary({"task_boundary": boundary | {"task_quote": "invented task"}}, ctx)


def test_conflicting_supporting_files_are_not_overwritten():
    packages = {n: ({}, {"SKILL.md": _skill_md(n), "setup.py": n.encode()}) for n in ["design", "verify"]}
    with pytest.raises(CandidateStateError, match="setup.py"):
        merge.compose_project("delivery", ["delivery", "design", "verify"], packages, {
            "content": "Unified workflow", "description": "Development delivery",
            "file_plan": [{"action": "keep", "inputs": ["design/setup.py", "verify/setup.py"],
                           "path": "setup.py", "reason": "shared entry"}]})


def test_project_merge_requires_all_inputs_rewrites_script_retires_old_doc_and_preserves_bytes():
    packages = {"assemble": ({}, {"SKILL.md": _skill_md("assemble"), "scripts/run.py": b"mode='delegate'\n",
                                  "references/old.md": b"Delegate the review", "asset.bin": b"\xff\0"}),
                "send": ({}, {"SKILL.md": _skill_md("send"), "references/old.md": b"Deliver the result."})}
    names = ["assemble", "send"]
    plan = [{"action": "write", "inputs": ["assemble/scripts/run.py"], "path": "scripts/run.py",
             "base": "assemble/scripts/run.py", "edits": [{"old": "'delegate'", "new": "'self'"}], "reason": "self"},
            {"action": "drop", "inputs": ["assemble/references/old.md"], "reason": "superseded"},
            {"action": "keep", "inputs": ["send/references/old.md"], "path": "references/delivery.md",
             "reason": "rename"}]
    written = {"description": "Self review", "content": "[Deliver](references/delivery.md)", "file_plan": plan}
    with pytest.raises(CandidateStateError, match="asset.bin"):
        merge.compose_project(names[0], names, packages, written)
    plan.append({"action": "keep", "inputs": ["assemble/asset.bin"], "path": "asset.bin", "reason": "resource"})
    output, audit = merge.compose_project(names[0], names, packages, written)
    assert output["asset.bin"] == b"\xff\0" and output["scripts/run.py"] == b"mode='self'\n"
    assert "references/old.md" not in output and len(audit) == 4
    with pytest.raises(CandidateStateError, match="不存在"):
        merge.compose_project(names[0], names, packages, {**written, "content": "[Old](references/old.md)"})


@pytest.mark.asyncio
async def test_second_pass_must_account_for_every_unselected_route_and_keeps_tenant_blacklist():
    rows = {name: {"name": name} for name in ["plan", "deploy", "inventory", "unrelated"]}
    first = {"target": "plan", "sources": ["deploy"], "reason": "same workflow"}
    incomplete = {**first, "remaining": {"unrelated": "independent deliverable"}}
    revised = {"target": "delivery", "sources": ["plan", "deploy", "inventory"],
               "reason": "inventory accepts the deployed system", "remaining": incomplete["remaining"]}
    llm = SimpleNamespace(chat=AsyncMock(side_effect=[json.dumps(x) for x in [first, incomplete, first, revised]]))
    config = {"evolution_blacklist_enabled": True, "prompt_overrides": {"evolution_blacklist": "TEAM EXCLUSION"}}
    with pytest.raises(ValueError, match="其余入口"):
        await merge.review_catalog(llm, rows, [], config)
    assert await merge.review_catalog(llm, rows, [], config) == revised
    assert all("TEAM EXCLUSION" in call.args[0][0]["content"] for call in llm.chat.await_args_list)


@pytest.mark.asyncio
async def test_routing_review_receives_rejected_directions():
    rows = {name: {"name": name} for name in ["one", "two"]}
    rejected = [{
        "candidate_id": "c1", "target": "merged", "sources": ["one", "two"],
        "proposed_action": "create", "rejection": {"reason": "keep separate"}, "decided_at": "",
    }]
    llm = SimpleNamespace(chat=AsyncMock(return_value=json.dumps({"sources": [], "reason": "already rejected"})))
    config = {"evolution_blacklist_enabled": True, "prompt_overrides": {"evolution_blacklist": "NO MERGE"}}
    assert await merge.review_catalog(llm, rows, [], config, rejected=rejected) == {
        "sources": [], "reason": "already rejected"}
    call = llm.chat.await_args_list[0]
    assert json.loads(call.args[0][1]["content"])["rejected"] == rejected
    assert "NO MERGE" in call.args[0][0]["content"]


def test_auto_merge_guard_blocks_rejected_directions_even_under_new_names():
    update_rejected = {"target": "call-high", "sources": ["byteplus", "volcano"], "proposed_action": "update"}
    create_rejected = {"target": "model-deck", "sources": ["onepage", "miaoda"], "proposed_action": "create"}
    rejected = [update_rejected, create_rejected]
    assert merge.rejected_direction(rejected, "html-deck", ["byteplus", "call-high", "volcano"],
                                    target_exists=False) is update_rejected
    assert merge.rejected_direction(rejected, "call-high", ["byteplus", "volcano"],
                                    target_exists=True) is update_rejected
    assert merge.rejected_direction(rejected, "another-name", ["onepage", "miaoda"],
                                    target_exists=False) is create_rejected
    assert merge.rejected_direction(rejected, "new-skill", ["other-a", "other-b"], target_exists=False) is None


@pytest.mark.postgres
def test_rejected_routing_directions_reads_merge_target_sources_and_feedback(pg_env):
    tx, tenant = pg_env.tx, "alpha"
    repo = CandidateRepository(tx)

    async def prepare(conn):
        cfg = await load_skills_config(ConfigRepository(tx), conn)
        plan = {
            "target": "delivery", "sources": [{"name": "design"}, {"name": "verify"}],
            "reason": "one delivery", "excluded": [], "remaining": {}, "requested_by": "evolution",
            "route_checks": [], "file_plan": [], "external_conflicts": [],
        }
        item = await repo.create(
            conn, tenant_id=tenant, skill_name="delivery", base_version=0, proposed_action="create",
            limits=cfg.bundle_limits, bundle={"SKILL.md": _skill_md("delivery")},
            detail={"routing_merge": plan, "rationale": plan["reason"], "session_ids": []},
        )
        await repo.transition(
            conn, tenant_id=tenant, candidate_id=item["candidate_id"], to_status="rejected",
            actor="admin", expected_revision=item["revision"], reason="manual review",
            decision={"status": "rejected", "mode": "manual", "accepted": False,
                      "rejection": {"category": "team_policy", "reason": "keep separate"}},
        )

    _run(pg_env, tenant, prepare)
    rows = _run(pg_env, tenant, lambda c: repo.rejected_routing_directions(c))
    assert len(rows) == 1
    assert rows[0]["target"] == "delivery"
    assert rows[0]["sources"] == ["design", "verify"]
    assert rows[0]["proposed_action"] == "create"
    assert rows[0]["rejection"] == {"category": "team_policy", "reason": "keep separate"}


@pytest.mark.postgres
def test_admin_selects_published_and_candidate_and_stale_form_cannot_enqueue(pg_env, tmp_path, monkeypatch):
    with _pod(pg_env, tmp_path, monkeypatch, pod="route") as client:
        assert client.get("/api/skill-consolidation", headers=H).status_code == 401
        _login(client, bootstrap=True)
        def publish(name):
            return _run(pg_env, "default", lambda c: SkillLibraryRepository(pg_env.tx).commit_bundle(
                c, tenant_id="default", name=name, bundle={"SKILL.md": _skill_md(name)},
                limits=BundleLimits(), mutation_id=name))
        publish("deploy")
        _run(pg_env, "default", lambda c: CandidateRepository(pg_env.tx).create(
            c, tenant_id="default", skill_name="verify", bundle={"SKILL.md": _skill_md("verify")},
            limits=BundleLimits()))
        previous = client.get("/api/skill-consolidation", headers=H).json()
        assert previous["can_create_target"] is True
        body = {"fingerprint": previous["fingerprint"], "target": "deploy", "sources": ["verify"],
                "reason": "Verify deployment as part of the delivery"}
        publish("third")
        assert client.post("/api/skill-consolidation", headers=H, json=body).status_code == 409
        monkeypatch.setattr("team_skills.api.consolidation.snapshot", lambda _: SimpleNamespace(
            connections=[{"connection_id": "ma", "enabled": True, "config": {"display_name": "MA"}}],
        ))
        current = client.get("/api/skill-consolidation", headers=H).json()
        assert current["can_create_target"] is False
        body["fingerprint"] = current["fingerprint"]
        forbidden = client.post("/api/skill-consolidation", headers=H, json={
            **body, "target": "delivery", "sources": ["deploy", "verify"],
        })
        assert forbidden.status_code == 409
        assert "请选择已有的 Skill" in forbidden.json()["detail"]
        accepted = client.post("/api/skill-consolidation", headers=H, json=body)
        assert accepted.status_code == 202, accepted.text
        assert client.get(accepted.json()["status_url"], headers=H).json()["status"] == "queued"
        jobs = client.get("/api/skill-consolidation/jobs", headers=H).json()["jobs"]
        assert [(j["job_id"], j["worker_status"]) for j in jobs] == [(accepted.json()["job_id"], "queued")]
        assert client.post("/api/skill-consolidation", headers=H, json=body).status_code == 409


@pytest.mark.postgres
def test_auto_team_catalog_independent_of_ma_ranges_and_cloud_bindings(pg_env):
    from team_skills.evolution.schedule import evolution_tick, team_catalog_tick

    tx, tenant = pg_env.tx, "alpha"
    configs = ConfigRepository(tx)
    services = SimpleNamespace(tx=tx, extras={"config_repo": configs}, tasks=WorkerTaskRepository(tx))

    async def seed(conn):
        cfg = await load_skills_config(configs, conn)
        await configs.write_tenant_module(conn, module="skills", expected_revision=cfg.revision,
            config={**cfg.config, "evolution_trigger_mode": "automatic", "ma_evidence_ranges": [
                {"connection_id": "origin", "skill_id": "remote", "skill_name": "shadow", "min_version": 1}]})
        for name in ("deploy", "verify", "shadow"):
            await SkillLibraryRepository(tx).commit_bundle(conn, tenant_id=tenant, name=name,
                bundle={"SKILL.md": _skill_md(name)}, limits=BundleLimits(), mutation_id=name)
        await conn.execute("INSERT INTO ma_connections(tenant_id,connection_id,target_fingerprint) "
                           "VALUES ($1,'origin','fingerprint')", tenant)
        await conn.execute("INSERT INTO ma_resource_bindings(tenant_id,connection_id,kind,logical_name,record) "
                           "VALUES ($1,'origin','skill','shadow','{}')", tenant)
    _run(pg_env, tenant, seed)
    assert tx.pool.run(evolution_tick(services, tenant_id=tenant))["state"] == "insufficient_sessions"
    result = tx.pool.run(team_catalog_tick(services, tenant_id=tenant))
    command = _run(pg_env, tenant, lambda c: EvolutionRepository(tx).command(c, result["job_id"]))
    assert [r["name"] for r in command["payload"]["catalog"]] == ["deploy", "verify"]
    assert tx.pool.run(team_catalog_tick(services, tenant_id=tenant))["existing_job_id"] == result["job_id"]


@pytest.mark.postgres
@pytest.mark.parametrize("stale", [False, True])
def test_worker_stages_mixed_merge_and_publication_is_atomic(pg_env, monkeypatch, stale):
    tx = pg_env.tx
    lib, repo, history = SkillLibraryRepository(tx), CandidateRepository(tx), EvolutionRepository(tx)
    services = SimpleNamespace(tx=tx, extras={"config_repo": ConfigRepository(tx)}, tasks=SimpleNamespace(
        enqueue=WorkerTaskRepository(tx).enqueue, require_current=AsyncMock()))
    tenant = "alpha"
    names = ["design", "verify", "inventory"]

    async def prepare(conn):
        cfg = await load_skills_config(services.extras["config_repo"], conn)
        for n in names[:2]:
            await lib.commit_bundle(conn, tenant_id=tenant, name=n, bundle={"SKILL.md": _skill_md(n)},
                                    limits=BundleLimits(), mutation_id=n)
        draft = await repo.create(conn, tenant_id=tenant, skill_name=names[2], proposed_action="create",
            limits=BundleLimits(), bundle={"SKILL.md": _skill_md(names[2]), "data.txt": b"retained"},
            detail={"session_ids": ["s1"], "execution_provenance": [{"type": "desktop", "connection_id": "client"}]})
        await conn.execute(f"INSERT INTO {tx.pool.schema}.skill_evidence "
            "(tenant_id,skill_name,session_id,content_hash,projection) VALUES ($1,$2,'s1','hash',$3::jsonb)",
            tenant, "__no_skill__", json.dumps({"_sop_turns": [{"turn": 1, "text": "Verify my deployment"}]}))
        job = await merge.schedule_review(conn, services, tenant, cfg)
        assert (await merge.schedule_review(conn, services, tenant, cfg))["state"] == "catalog_review_active"
        return job["job_id"], draft["candidate_id"], cfg

    key, draft_id, cfg = _run(pg_env, tenant, prepare)
    command = _run(pg_env, tenant, lambda c: history.command(c, key))
    task = SimpleNamespace(task_id=key, tenant_id=tenant)
    responses = [
        {"target": "delivery", "sources": names, "reason": "one completed delivery"},
        {"description": "Deliver the verified integration", "content": "Prepare, implement and verify delivery.",
         "file_plan": [{"action": "keep", "inputs": ["inventory/data.txt"], "path": "data.txt", "reason": "input"}]},
        {"routes": [{"id": "s1:1", "before": "verify", "after": "delivery"}]},
    ]
    llm = SimpleNamespace(chat=AsyncMock(side_effect=[json.dumps(x) for x in responses]))
    monkeypatch.setattr("team_skills.evolution.model.model_for", AsyncMock(return_value=llm))
    tx.pool.run(merge.run(task, services, command["payload"]))
    result = _run(pg_env, tenant, lambda c: history.command(c, key))["result"]
    cid = result["candidate_id"]
    item = _run(pg_env, tenant, lambda c: repo.require(c, cid))
    assert item["detail"]["routing_merge"]["route_checks"][0]["query"] == "Verify my deployment"
    assert item["status"] == "open"
    assert _run(pg_env, tenant, lambda c: lib.get_skill(c, "delivery")) is None
    assert {r["name"] for r in _run(pg_env, tenant, lib.list_skills)} == set(names[:2])
    assert not _run(pg_env, "beta", lambda c: merge.catalog(c, tx))
    bundle = _run(pg_env, tenant, lambda c: repo.read_bundle(c, cid))
    assert bundle["data.txt"] == b"retained"
    if not stale:
        selection = dict(target="delivery", sources=names, reason="one completed delivery",
                         rebuild={k: item[k] for k in ("candidate_id", "revision", "tree_sha256")})
        async def rebuild(conn):
            unlocked = await merge.rebuild_inputs(conn, tx, await merge.catalog(conn, tx), selection, "")
            return await merge.enqueue(conn, services, tenant, cfg, "routing:second", unlocked, selection, "admin")
        second = _run(pg_env, tenant, rebuild)
        other = _run(pg_env, tenant, lambda c: history.command(c, second["job_id"]))
        llm.chat.side_effect = [json.dumps(x) for x in [
            {**responses[1], "file_plan": [{"inputs": ["inventory/data.txt", "delivery/data.txt"], "action": "write",
                                            "reason": "integrate both", "path": "data.txt", "content": "v2"}]},
            responses[2]]]
        tx.pool.run(merge.run(SimpleNamespace(task_id=second["job_id"], tenant_id=tenant), services, other["payload"]))
        updated = _run(pg_env, tenant, lambda c: repo.require(c, cid))
        assert updated["revision"] == 2 and not updated["detail"].get("user_modified")
        assert _run(pg_env, tenant, lambda c: repo.read_bundle(c, cid))["data.txt"] == b"v2"
        with pytest.raises(CandidateStateError, match="已变化"):
            _run(pg_env, tenant, rebuild)
        item = updated
        bundle = _run(pg_env, tenant, lambda c: repo.read_bundle(c, cid))

    async def publish(conn):
        return await publish_candidate(conn, task, services, {
            "mode": "confirm", "actor": "operator", "operator_decision": "reviewed merged package",
            "candidate_id": cid, "skill_name": "delivery", "revision": item["revision"],
            "base_version": 0, "baseline": {},
            "config_revision": cfg.revision, "config": cfg.config,
        }, item, bundle, "not_run")

    if stale:
        _run(pg_env, tenant, lambda c: repo.revise_content(c, tenant_id=tenant, candidate_id=draft_id,
             actor="operator", bundle={"SKILL.md": _skill_md("inventory", body="new edit")}, limits=cfg.bundle_limits))
        with pytest.raises(CandidateStateError, match="来源版本"):
            _run(pg_env, tenant, publish)
        assert {r["name"] for r in _run(pg_env, tenant, lib.list_skills)} == set(names[:2])
        assert _run(pg_env, tenant, lambda c: repo.require(c, draft_id))["status"] == "open"
    else:
        _run(pg_env, tenant, publish)
        assert [r["name"] for r in _run(pg_env, tenant, lib.list_skills)] == ["delivery"]
        assert _run(pg_env, tenant, lambda c: repo.require(c, draft_id))["decision"]["merged_into"] == cid
        assert _run(pg_env, tenant, lib.routing_history)[0]["reason"] == "one completed delivery"
        assert {(r["name"], r["reason"], r["target"]) for r in _run(pg_env, tenant, lib.current_tombstones)} == {
            (name, "merged", "delivery") for name in names[:2]}
        original = _run(pg_env, tenant, lambda c: lib.read_version_bundle(c, "design", 1))
        assert original["SKILL.md"] == _skill_md("design")


@pytest.mark.postgres
def test_team_library_merge_candidate_can_be_renamed_and_retires_former_destination(pg_env):
    tx, tenant = pg_env.tx, "alpha"
    lib, repo = SkillLibraryRepository(tx), CandidateRepository(tx)
    services = SimpleNamespace(tx=tx, extras={"config_repo": ConfigRepository(tx)}, tasks=SimpleNamespace(
        enqueue=WorkerTaskRepository(tx).enqueue, require_current=AsyncMock()))

    async def prepare(conn):
        cfg = await load_skills_config(services.extras["config_repo"], conn)
        for name in ("design", "verify"):
            await lib.commit_bundle(conn, tenant_id=tenant, name=name, bundle={"SKILL.md": _skill_md(name)},
                                    limits=BundleLimits(), mutation_id=name)
        rows = {r["name"]: r for r in await merge.catalog(conn, tx)}
        plan = {"target": "design", "sources": [rows["verify"]], "reason": "one completed delivery",
                "excluded": [], "remaining": {}, "requested_by": "admin", "route_checks": [],
                "file_plan": [], "external_conflicts": []}
        item = await repo.create(conn, tenant_id=tenant, skill_name="design", base_version=rows["design"]["version"],
            proposed_action="update", limits=cfg.bundle_limits,
            bundle={"SKILL.md": _skill_md("design", body="Merged delivery")},
            detail={"routing_merge": plan, "rationale": plan["reason"], "session_ids": []})
        renamed = await merge.rename_candidate(conn, tx, tenant, "", item["candidate_id"], item["revision"],
                                               "delivery", "admin", cfg.bundle_limits)
        old = await repo.require(conn, item["candidate_id"])
        plan_after = renamed["detail"]["routing_merge"]
        bundle = await repo.read_bundle(conn, renamed["candidate_id"])
        task = SimpleNamespace(task_id="rename-publish", tenant_id=tenant)
        await publish_candidate(conn, task, services, {
            "mode": "confirm", "actor": "operator", "operator_decision": "reviewed renamed package",
            "candidate_id": renamed["candidate_id"], "skill_name": "delivery", "revision": renamed["revision"],
            "base_version": 0, "baseline": {}, "config_revision": cfg.revision, "config": cfg.config,
        }, renamed, bundle, "not_run")
        return renamed, old, plan_after, bundle

    renamed, old, plan_after, bundle = _run(pg_env, tenant, prepare)
    assert renamed["skill_name"] == "delivery" and renamed["base_version"] == 0
    assert old["status"] == "archived"
    assert plan_after["target"] == "delivery" and plan_after["renamed_from"] == "design"
    assert [r["name"] for r in plan_after["sources"]] == ["design", "verify"]
    assert bundle["SKILL.md"].decode().splitlines()[1].startswith("name: delivery")
    assert [r["name"] for r in _run(pg_env, tenant, lib.list_skills)] == ["delivery"]
    assert {(r["name"], r["reason"], r["target"]) for r in _run(pg_env, tenant, lib.current_tombstones)} == {
        ("design", "merged", "delivery"), ("verify", "merged", "delivery")}


@pytest.mark.postgres
def test_team_library_rename_of_new_name_merge_keeps_sources(pg_env):
    tx, tenant = pg_env.tx, "alpha"
    lib, repo = SkillLibraryRepository(tx), CandidateRepository(tx)

    async def run(conn):
        cfg = await load_skills_config(ConfigRepository(tx), conn)
        for name in ("design", "verify"):
            await lib.commit_bundle(conn, tenant_id=tenant, name=name, bundle={"SKILL.md": _skill_md(name)},
                                    limits=BundleLimits(), mutation_id=name)
        rows = {r["name"]: r for r in await merge.catalog(conn, tx)}
        plan = {"target": "delivery", "sources": [rows["design"], rows["verify"]], "reason": "one delivery",
                "excluded": [], "remaining": {}, "requested_by": "admin", "route_checks": [],
                "file_plan": [], "external_conflicts": []}
        item = await repo.create(conn, tenant_id=tenant, skill_name="delivery", base_version=0,
            proposed_action="create", limits=cfg.bundle_limits,
            bundle={"SKILL.md": _skill_md("delivery")},
            detail={"routing_merge": plan, "rationale": plan["reason"], "session_ids": []})
        renamed = await merge.rename_candidate(conn, tx, tenant, "", item["candidate_id"], item["revision"],
                                               "delivery-v2", "admin", cfg.bundle_limits)
        return renamed, [r["name"] for r in renamed["detail"]["routing_merge"]["sources"]]

    renamed, sources = _run(pg_env, tenant, run)
    assert renamed["skill_name"] == "delivery-v2"
    assert sources == ["design", "verify"]
