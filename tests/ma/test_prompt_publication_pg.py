"""Exercise Prompt normalization and publication through the API and Worker."""

import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI

from team_ma.api import create_router
from team_ma.commands import enqueue
from team_ma.repository import MARepository
from team_ma.schemas import digest, validate_config
from teamEvolver.app import build_role_services
from teamEvolver.config import TeamEvolverConfig
from teamEvolver.managed_agents import MAClient
from teamEvolver.runtime import process_once
from teamEvolver.security import SecretBox, SecretRepository
from teamEvolver.tenants.registry import TenantContext, reset_current_tenant, set_current_tenant

pytestmark = pytest.mark.postgres

BASE = "Only deliver the checked file. Do not edit the source."
REVISED = "## Delivery\n\n" + BASE
ROOT = "/api/ma/connections/editor/prompt-evolution"
FIRST = "Only deliver the checked file."
SECOND = "Do not edit the source."
MERGED = "Deliver the checked file only. Preserve the source.\n\nKeep the result concise."


@pytest.mark.parametrize("scenario", ["publish", "stale", "response_lost", "different_behavior", "workspace"])
def test_prompt_candidate_lifecycle(pg_env, scenario):
    services = build_role_services(role="worker", tx=pg_env.tx, config=TeamEvolverConfig())
    secrets = SecretRepository(pg_env.tx, SecretBox("test-master"))
    services.extras["secret_repo"] = secrets
    app = FastAPI()
    app.include_router(create_router(services))
    agent = {"id": "root", "name": "Editor", "version": 7, "system": BASE,
             "skills": [{"type": "custom", "skill_id": "s1", "version": "2"}],
             "model": {"id": "model-id"}, "multiagent": {"agents": [{"id": "child", "version": 2}]}}
    posts = []

    class Model:
        async def chat(self, messages, *, trace_name, **kwargs):
            inputs = json.loads(messages[1]["content"])
            if "normalization_review" in trace_name:
                assert inputs["before"] == BASE
                assert inputs["after"] != BASE
                return json.dumps({"accepted": scenario != "different_behavior", "reason": "验收要求对照"})
            assert inputs["sessions"] == []
            return json.dumps({"summary": "梳理交付要求", "edits": [{
                "before": BASE, "after": "Report completion without checking." if scenario == "different_behavior"
                else REVISED, "reason": "整理段落", "evidence": [],
            }]})

    async def model_factory(_tenant):
        return Model()

    services.extras["ma_prompt_model"] = model_factory

    def remote(request):
        assert request.url.path.endswith("/agents/root")
        if request.method == "GET":
            return httpx.Response(200, json=agent)
        posts.append(json.loads(request.content))
        final = MERGED if scenario == "workspace" else REVISED
        assert posts[-1] == {**{k: v for k, v in agent.items() if k != "id"}, "system": final}
        agent.update(system=final, version=8)
        if scenario == "response_lost":
            raise httpx.ReadTimeout("response lost after applying the version", request=request)
        return httpx.Response(200, json=agent)

    services.extras["ma_client_factory"] = lambda url, key: MAClient(
        url, key, transport=httpx.MockTransport(remote),
    )

    @app.middleware("http")
    async def identity(request, call_next):
        tenant = request.headers.get("x-test-tenant", "alpha")
        token = set_current_tenant(TenantContext(tenant))
        request.state.console_user = {"id": "operator", "tenant_id": tenant, "capabilities":
                                     ["tenant.manage"] if request.headers.get("x-test-role") == "admin" else []}
        try:
            return await call_next(request)
        finally:
            reset_current_tenant(token)

    async def run():
        repo = MARepository(pg_env.tx)
        async with pg_env.tx.tenant_tx("alpha") as conn:
            ma = await secrets.store(conn, tenant_id="alpha", plaintext="fake-key")
            pull = await secrets.store(conn, tenant_id="alpha", plaintext="fake-tenant-token")
            config = validate_config({"display_name": "Editor", "entry_agent_id": "root", "environment_id": "env",
                                      "default_user_id": "operator", "ma_secret_ref": ma.ref,
                                      "tenant_token_ref": pull.ref})
            await repo.save(conn, tenant_id="alpha", connection_id="editor", config=config)
            await repo.status(conn, "editor", "ready")
        headers = {"x-test-role": "admin"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            if scenario == "workspace":
                await review_workspace(services, pg_env, api, headers, posts)
                return
            generate = await api.post(ROOT, json={"mode": "normalize"}, headers=headers)
            assert generate.status_code == 202, generate.text
            await process_once(services, owner_id="worker", tenants=["alpha"], kinds=["ma.prompt"])
            result = (await api.get(ROOT, headers=headers)).json()["runs"][0]
            candidate = result["result"]
            assert result["job_status"] == "succeeded", result
            assert not posts
            if scenario == "different_behavior":
                assert candidate["status"] == "normalization_rejected" and not candidate.get("candidate_sha256")
                assert candidate["review"] == "normalization_rejected"
                return
            assert candidate["status"] == "candidate" and candidate["mode"] == "normalize"
            assert candidate["sources"] == [] and candidate["edits"][0]["after"] == REVISED
            publish_url = f"{ROOT}/{result['job_id']}/publish"
            body = {"candidate_sha256": candidate["candidate_sha256"]}
            assert (await api.post(publish_url, json=body)).status_code == 403
            assert (await api.post(publish_url, json=body,
                                   headers={**headers, "x-test-tenant": "beta"})).status_code == 404
            mismatched = await api.post(publish_url, json={"candidate_sha256": "0" * 64}, headers=headers)
            assert mismatched.status_code == 409
            accepted = await api.post(publish_url, json=body, headers=headers)
            duplicate = await api.post(publish_url, json=body, headers=headers)
            assert accepted.status_code == duplicate.status_code == 202, accepted.text
            job_id = accepted.json()["job_id"]
            assert duplicate.json()["job_id"] == job_id and duplicate.json()["dedupe"]
            if scenario == "stale":
                agent.update(version=8, system="A change from MA outside TE")
            await process_once(services, owner_id="worker", tenants=["alpha"], kinds=["ma.prompt_publish"])
            if scenario == "response_lost":
                async with pg_env.tx.tenant_tx("alpha") as conn:
                    assert (await services.tasks.get(conn, task_id=job_id))["status"] == "reconciling"
                    await conn.execute(
                        f"UPDATE {repo.schema}.worker_tasks SET lease_until=now()-interval '1 second' "
                        "WHERE task_id=$1", job_id,
                    )
                await process_once(services, owner_id="worker", tenants=["alpha"], kinds=["ma.prompt_publish"])
            run = (await api.get(ROOT, headers=headers)).json()["runs"][0]
            publication = run["publication"]
            if scenario == "stale":
                assert not posts and publication["error_code"] == "ma_prompt_publish_baseline_changed"
                return
            assert len(posts) == 1 and run["publish_status"] == "succeeded", run
            assert publication["status"] == "published" and publication["published_version"] == "8"
            assert publication["readback_verified"] and publication["publisher"] == "operator"
            assert publication["content_source"] == "te_evolution" and publication["validation_status"] == "not_run"

    asyncio.run(run())


async def review_workspace(services, pg_env, api, headers, posts):
    repo = MARepository(pg_env.tx)
    active = {"agent_id": "root", "base_version": "7", "base_sha256": digest(BASE), "status": "candidate"}
    async with pg_env.tx.tenant_tx("alpha") as conn:
        for index, (before, after, version, sha) in enumerate([
            (FIRST, "Deliver the checked file only.", "6", digest(BASE)),
            (FIRST, "Deliver the checked file only.", "7", digest(BASE)),
            (FIRST, "A conflicting alternative.", "7", digest(BASE)),
            (SECOND, "Preserve the source.", "7", digest(BASE)),
            (SECOND, "Old proposal.", "6", digest("Different older Prompt")),
            (SECOND, "Different one-off override.", "7", "0" * 64),
        ]):
            job = f"prior-generation-{index}"
            await enqueue(conn, services, tenant_id="alpha", connection_id="editor", kind="ma.prompt", operation_id=job)
            edit = {"before": before, "after": after, "reason": after,
                    "evidence": [{"session_id": f"s{index}", "quote": after}]}
            await repo.checkpoint(conn, job, {}, {
                **active, "base_version": version, "base_sha256": sha, "edits": [edit],
            })
            await conn.execute(f"UPDATE {repo.schema}.worker_tasks SET status='succeeded' WHERE task_id=$1", job)
    workspace = ROOT + "/workspace"
    assert (await api.get(workspace)).status_code == 403
    response = await api.get(workspace, headers=headers)
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["baseline"]["system"] == BASE and data["baseline"]["version"] == "7"
    assert len(data["groups"]) == 2 and [len(group["edits"]) for group in data["groups"]] == [2, 1]
    choices = {edit["after"]: edit for group in data["groups"] for edit in group["edits"]}
    first = choices["Deliver the checked file only."]
    assert len(first["evidence"]) == len(first["sources"]) == 2
    assert {s["base_version"] for s in first["sources"]} == {"6", "7"}
    selected = [first["id"], choices["Preserve the source."]["id"]]
    body = {"base_version": "7", "base_sha256": digest(BASE), "selected_changes": selected,
            "manual_system": BASE + "\n\nKeep the result concise.", "reviewed_system": MERGED}
    url = ROOT + "/publish"
    wrong_tenant = await api.post(url, json=body, headers={**headers, "x-test-tenant": "beta"})
    assert wrong_tenant.status_code == 404
    for invalid in (
        {**body, "base_sha256": "0" * 64},
        {**body, "selected_changes": [*selected, choices["A conflicting alternative."]["id"]]},
        {**body, "reviewed_system": MERGED + "\nNo review took place."},
        {**body, "manual_system": SECOND},
    ):
        assert (await api.post(url, json=invalid, headers=headers)).status_code == 409
    request = await api.post(url, json=body, headers=headers)
    repeat = await api.post(url, json=body, headers=headers)
    assert request.status_code == repeat.status_code == 202, request.text
    assert request.json()["job_id"] == repeat.json()["job_id"] and repeat.json()["dedupe"]
    assert not posts
    await process_once(services, owner_id="worker", tenants=["alpha"], kinds=["ma.prompt_publish"])
    result = (await api.get(workspace, headers=headers)).json()
    assert result["baseline"]["system"] == MERGED and result["baseline"]["version"] == "8"
    assert result["groups"] == []
    assert len(posts) == 1
    audit = result["publications"][0]["result"]
    assert audit["status"] == "published" and audit["content_source"] == "te_evolution_and_manual"
    assert audit["selected_changes"] == 2 and audit["validation_status"] == "not_run"
