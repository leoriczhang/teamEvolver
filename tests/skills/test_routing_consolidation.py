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
        merge.compose_bundle("delivery", ["delivery", "design", "verify"], packages,
                             {"content": "Unified workflow", "description": "Development delivery"})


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
        {"description": "Deliver the verified integration", "content": "Prepare, implement and verify delivery."},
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

    async def publish(conn):
        return await publish_candidate(conn, task, services, {
            "mode": "confirm", "actor": "operator", "operator_decision": "reviewed merged package",
            "candidate_id": cid, "skill_name": "delivery", "revision": 1, "base_version": 0, "baseline": {},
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
