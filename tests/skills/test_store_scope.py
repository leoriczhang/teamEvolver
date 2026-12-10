"""Cloud Skill snapshots must reach endpoints through nested FastAPI routers."""
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from team_ma.skill_store import CloudSnapshot
from team_skills.api import candidates
from team_skills.api.candidates import CandidateRepository
from team_skills.api.candidates import create_router as candidates_router
from team_skills.api.store_scope import install
from team_skills.library.store import snapshot
from teamEvolver.managed_agents import MAError


@pytest.mark.parametrize("nested", [False, True])
def test_workbench_uses_cloud_snapshot_instead_of_stale_team_version(nested):
    calls = []
    services = SimpleNamespace(tx=SimpleNamespace(), extras={})

    class Provider:
        async def load(self, tenant, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(provider=self, tenant=tenant, version=53)

    provider = Provider()
    provider.services = services
    services.extras["cloud_skill_provider"] = provider
    workbench = APIRouter()

    @workbench.get("/api/replay-lab/workspace")
    async def workspace():
        value = snapshot(services.tx)
        return {"version": value.version if value else 46}

    router = APIRouter()
    if nested:
        inner = APIRouter()
        inner.include_router(workbench)
        router.include_router(inner)
    else:
        router = workbench
    install(router, services)
    app = FastAPI()
    app.include_router(router)
    response = TestClient(app).get("/api/replay-lab/workspace?connection_id=codingvideo")
    assert response.status_code == 200
    assert response.json()["version"] == 53
    assert calls == [{"versions": None, "connection_id": "codingvideo"}]


@pytest.mark.parametrize("path,method", [
    ("/api/replay-lab/runs/historical", "GET"),
    ("/api/replay-lab/datasets", "GET"),
    ("/api/replay-lab/datasets", "POST"),
])
def test_historical_reads_and_dataset_edits_do_not_depend_on_cloud(path, method):
    services = SimpleNamespace(tx=SimpleNamespace(), extras={})

    class Provider:
        async def load(self, *args, **kwargs):
            raise AssertionError("Historical experiments must remain available offline")

    services.extras["cloud_skill_provider"] = Provider()
    child = APIRouter()

    @child.api_route(path, methods=[method])
    async def historical():
        assert snapshot(services.tx) is None
        return {"version": 51}

    router = APIRouter()
    router.include_router(child)
    install(router, services)
    app = FastAPI()
    app.include_router(router)
    response = TestClient(app).request(method, path)
    assert response.status_code == 200
    assert response.json()["version"] == 51


def test_candidate_listing_reads_postgres_even_when_cloud_is_unavailable(monkeypatch):
    conn = object()

    @asynccontextmanager
    async def tenant_tx(tenant):
        yield conn

    class UnavailableCloud:
        async def load(self, *args, **kwargs):
            raise MAError(503, "CloudUnavailable")

    services = SimpleNamespace(tx=SimpleNamespace(tenant_tx=tenant_tx),
                               extras={"config_repo": object(), "cloud_skill_provider": UnavailableCloud()})
    listing = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(CandidateRepository, "list", listing)
    router = APIRouter()
    router.include_router(candidates_router(services))
    install(router, services)
    app = FastAPI()
    app.include_router(router)
    response = TestClient(app).get("/api/skill-candidates?compact=true")
    assert response.status_code == 200
    assert response.json()["candidates"] == []
    listing.assert_awaited_once_with(conn, scope="open", limit=20, offset=0, compact=True)


def test_experience_review_queue_survives_ma_outage_without_exposing_unsourced_notes(monkeypatch):
    @asynccontextmanager
    async def tenant_tx(tenant):
        yield object()

    class UnavailableCloud:
        async def load(self, *_args, **_kwargs):
            raise MAError(503, "CloudUnavailable")

    services = SimpleNamespace(tx=SimpleNamespace(tenant_tx=tenant_tx, pool=SimpleNamespace(schema="app")),
                               extras={"config_repo": object(), "cloud_skill_provider": UnavailableCloud()})
    supported = {
        "draft_id": "a" * 64, "connection_id": "ecommerce", "skill_name": "demo",
        "path": "References/Experience/review.md", "markdown": "# Review evidence",
        "sources": [{"session_id": "case", "turn": 1}],
    }
    monkeypatch.setattr(candidates.EvolutionRepository, "experience_drafts", AsyncMock(return_value=[
        supported, {**supported, "draft_id": "b" * 64, "markdown": "# Unsourced", "sources": []},
    ]))
    monkeypatch.setattr(candidates.SessionQueries, "logical_session_ids", AsyncMock(return_value={}))
    monkeypatch.setattr(candidates.SkillLibraryRepository, "list_skills", AsyncMock(return_value=[]))
    monkeypatch.setattr(CandidateRepository, "live_for_skill", AsyncMock(return_value=None))
    monkeypatch.setattr(CandidateRepository, "live_experience_topics", AsyncMock(return_value=[]))
    monkeypatch.setattr(CandidateRepository, "experience_cleanup_cutoffs", AsyncMock(return_value={}))
    router = APIRouter()
    router.include_router(candidates_router(services))
    install(router, services)
    app = FastAPI()
    app.include_router(router)
    response = TestClient(app).get("/api/skill-evolution/experience/drafts")
    assert response.status_code == 200
    drafts = response.json()["drafts"]
    assert [(item["draft_id"], item["status"]) for item in drafts] == [("a" * 64, "skill_unavailable")]
    assert drafts[0]["sources"] == supported["sources"]


@pytest.mark.parametrize("action", ["evaluate", "validate"])
@pytest.mark.parametrize("origin,expected", [("ecommerce", "ecommerce"), ("", "general")])
def test_candidate_command_uses_bound_connection_over_console_filter(monkeypatch, action, origin, expected):
    @asynccontextmanager
    async def tenant_tx(tenant):
        yield object()

    services = SimpleNamespace(tx=SimpleNamespace(tenant_tx=tenant_tx), extras={"config_repo": object()})
    connections = [{"connection_id": name, "enabled": True, "config": {"entry_agent_id": f"{name}-root"}}
                   for name in ("general", "ecommerce")]
    detail = {"baseline_identity": {"connection_id": origin}} if origin else {}
    monkeypatch.setattr(CandidateRepository, "require", AsyncMock(return_value={"detail": detail}))
    monkeypatch.setattr(candidates, "load_skills_config", AsyncMock())

    class Provider:
        async def load(self, tenant, *, versions, connection_id):
            bindings = {"a2v-story-script": {"connection": c, "record": {"id": f"{c['connection_id']}-skill",
                                                                        "agents": [c["config"]["entry_agent_id"]]}}
                        for c in connections if c["connection_id"] == connection_id}
            return CloudSnapshot(self, tenant, connections, bindings, connection_id)

    provider = Provider()
    provider.services = services
    services.extras["cloud_skill_provider"] = provider

    async def submit(conn, services, **kwargs):
        cloud = snapshot(services.tx)
        target = cloud.candidate_target("a2v-story-script", detail)
        return {"command_id": target["connection_id"]}

    monkeypatch.setattr(candidates, "submit_validation", submit)
    router = candidates_router(services)
    install(router, services)
    app = FastAPI()

    @app.middleware("http")
    async def authorize(request, call_next):
        request.state.console_user = {"service_root": True, "id": "reviewer"}
        return await call_next(request)

    app.include_router(router)
    response = TestClient(app).post(
        f"/api/skill-candidates/story/{action}", json={}, headers={"X-MA-Connection-Id": "general"},
    )
    assert response.status_code == 202, response.json()
    assert response.json()["job_id"] == expected


@pytest.mark.parametrize("fail", [False, True])
def test_nested_cloud_write_is_accepted_or_reports_cloud_failure(fail):
    services = SimpleNamespace(tx=SimpleNamespace(), extras={})

    class Provider:
        async def load(self, tenant, **kwargs):
            if fail:
                raise MAError(503, "CloudUnavailable")
            return SimpleNamespace(provider=self, tenant=tenant)

    provider = Provider()
    provider.services = services
    services.extras["cloud_skill_provider"] = provider
    child = APIRouter()

    @child.put("/api/replay-lab/workspace/note/file")
    async def write():
        assert snapshot(services.tx) is not None
        return {"status": "accepted", "job_id": "ma-skill:write"}

    router = APIRouter()
    router.include_router(child)
    install(router, services)
    app = FastAPI()
    app.include_router(router)
    response = TestClient(app).put("/api/replay-lab/workspace/note/file")
    assert response.status_code == (503 if fail else 202)
    assert response.json() == (
        {"detail": "MA HTTP 503: CloudUnavailable"} if fail else {"status": "accepted", "job_id": "ma-skill:write"}
    )
