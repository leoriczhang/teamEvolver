"""The workspace task feed reflects durable Worker and Replay state."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from team_replay.repository import ReplayRepository
from team_skills.evolution.repository import EvolutionRepository
from teamEvolver.app import create_app
from teamEvolver.operations.api import job_process
from teamEvolver.operations.task_process import TaskProcess
from teamEvolver.runtime import build_services
from teamEvolver.tenants.registry import TenantContext
from tests.support.postgres import _run


@pytest.mark.postgres
def test_workspace_jobs_follow_tenant_scope_and_durable_checkpoints(pg_env):
    services = build_services(role="api", tx=pg_env.tx)
    replay = ReplayRepository(pg_env.tx)
    evolution = EvolutionRepository(pg_env.tx)
    client = TestClient(create_app(services=services, tenant_resolver=lambda request: TenantContext("alpha")))

    async def seed(conn):
        for task_id, kind in (
            ("experience", "skill.experience"), ("skill", "skill.evolve"),
            ("replay", "dataset.run"), ("outside", "session.pull"), ("finished", "skill.evolve"),
        ):
            await services.tasks.enqueue(conn, tenant_id="alpha", task_id=task_id, kind=kind, subject_id="target")
        await conn.execute(
            f"UPDATE {pg_env.schema}.worker_tasks SET status='waiting_external',"
            " attempt=1,error_code='ma_replay_waiting' WHERE task_id='replay'",
        )
        await conn.execute(
            f"UPDATE {pg_env.schema}.worker_tasks SET status='succeeded' WHERE task_id='finished'",
        )
        await replay.accept(
            conn, tenant_id="alpha", domain="dataset", run_id="replay", subject_id="dataset-id",
            request={}, payload={"dataset": {"document": {"name": "来源验证", "cases": [
                {"case_id": "done"}, {"case_id": "waiting"},
            ]}}},
        )
        for case_id, status in (("done", "failed"), ("waiting", "historical_waiting")):
            await replay.save_case(conn, tenant_id="alpha", domain="dataset", run_id="replay",
                                   case={"case_id": case_id}, result={"status": status})
        await evolution.accept(
            conn, tenant_id="alpha", command_id="experience", kind="skill.experience", request={},
            payload={"target_skill": "video", "sources": [{"session_id": "private-source"}]},
        )
        await evolution.save_branch(
            conn, tenant_id="alpha", command_id="experience", key="experience-window:one", session_ids=[],
            result={"notes": ["private note"]},
        )

    async def other_tenant(conn):
        await services.tasks.enqueue(conn, tenant_id="beta", task_id="hidden", kind="replay.run")

    _run(pg_env, "alpha", seed)
    _run(pg_env, "beta", other_tenant)
    response = client.get("/api/jobs/active?limit=1")
    assert response.status_code == 200
    assert [job["job_id"] for job in response.json()["jobs"]] == ["replay"]
    assert response.json()["has_more"] is True
    assert {job["job_id"] for job in client.get("/api/jobs/active").json()["jobs"]} == {
        "experience", "skill", "replay",
    }
    filtered = client.get("/api/jobs/active?category=experience").json()["jobs"]
    assert [job["job_id"] for job in filtered] == ["experience"]
    assert client.get("/api/jobs/hidden/activity").status_code == 404
    assert client.get("/api/jobs/outside/activity").status_code == 404
    assert client.get("/api/jobs/finished/activity").json()["status"] == "succeeded"

    detail = client.get("/api/jobs/replay/activity").json()
    assert (detail["subject"], detail["status"], detail["completed"], detail["total"]) == (
        "来源验证", "waiting_external", 1, 2,
    )
    assert detail["next_check_at"]
    experience = client.get("/api/jobs/experience/activity").json()
    assert (experience["subject"], experience["source_count"], experience["checkpoints"]) == ("video", 1, 1)
    assert "private" not in str(experience) and "result_ref" not in experience


@pytest.mark.postgres
def test_job_event_stream_pushes_new_checkpoints_and_links_only_scoped_sources(pg_env, monkeypatch):
    services = build_services(role="api", tx=pg_env.tx)
    evolution = EvolutionRepository(pg_env.tx)
    job_id = "experience-stream"
    ready = threading.Event()

    async def seed(conn):
        await services.tasks.enqueue(conn, tenant_id="alpha", task_id=job_id, kind="skill.experience")
        await evolution.accept(
            conn, tenant_id="alpha", command_id=job_id, kind="skill.experience", request={},
            payload={"sources": [{"session_id": sid} for sid in ("archive-ark", "archive-te", "archive-ark")]},
        )
        await conn.execute(
            f"INSERT INTO {pg_env.schema}.sessions (tenant_id,session_id,meta) VALUES"
            " ('alpha','archive-ark','{\"title\":\"短片\",\"ma_parent_session_id\":\"sesn-20261209120000-alpha\"}'),"
            " ('alpha','archive-te','{\"title\":\"技术方案\"}')",
        )

    async def advance(conn):
        await evolution.save_branch(
            conn, tenant_id="alpha", command_id=job_id, key="experience-window:latest", session_ids=["archive-te"],
            result={"notes": [{"markdown": "Internal unreviewed model output"}]},
        )
        await conn.execute(
            f"UPDATE {pg_env.schema}.worker_tasks SET status='succeeded' WHERE task_id=$1", job_id,
        )

    original = TaskProcess.events

    async def with_latch(self, conn, worker_job):
        value = await original(self, conn, worker_job)
        ready.set()
        return value

    _run(pg_env, "alpha", seed)
    monkeypatch.setattr(TaskProcess, "events", with_latch)
    monkeypatch.setattr(job_process, "_REFRESH_SECONDS", 0.03)
    monkeypatch.setattr(job_process, "_STREAM_SECONDS", 4)
    client = TestClient(create_app(services=services, tenant_resolver=lambda request: TenantContext(
        request.headers.get("x-demo-tenant", "alpha"),
    )))
    prefix = f"/api/jobs/{job_id}/activity"
    with ThreadPoolExecutor() as pool:
        future = pool.submit(client.get, prefix + "/events")
        assert ready.wait(timeout=3)
        _run(pg_env, "alpha", advance)
        response = future.result(timeout=5)
    assert response.headers["content-type"].startswith("text/event-stream")
    frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert frames[0]["events"] == [] and frames[-1]["status"] == "succeeded"
    assert frames[-1]["events"][0]["step"] == "提炼窗口已完成"
    assert frames[-1]["events"][0]["notes"] == 1 and "unreviewed" not in response.text
    sources = client.get(prefix + "/sources").json()
    assert sources["total"] == 2
    assert sources["items"][0]["native_session_id"] == "sesn-20261209120000-alpha"
    assert sources["items"][1]["archived"] is True and sources["items"][1]["native_session_id"] is None
    for suffix in ("/events", "/sources"):
        assert client.get(prefix + suffix, headers={"x-demo-tenant": "beta"}).status_code == 404


@pytest.mark.postgres
def test_finished_experience_stays_in_calendar_and_checkpoints_page_before_precise_cursor(pg_env):
    services = build_services(role="api", tx=pg_env.tx)
    evolution = EvolutionRepository(pg_env.tx)
    client = TestClient(create_app(services=services, tenant_resolver=lambda request: TenantContext("alpha")))

    async def seed(conn):
        for task_id, kind, at in (
            ("past-experience", "skill.experience", "2026-01-04T16:00:00+00:00"),
            ("earlier-skill", "skill.evolve", "2026-01-04T15:59:59+00:00"),
        ):
            await services.tasks.enqueue(conn, tenant_id="alpha", task_id=task_id, kind=kind)
            await evolution.accept(conn, tenant_id="alpha", command_id=task_id, kind=kind, request={}, payload={})
            await conn.execute(
                f"UPDATE {pg_env.schema}.worker_tasks SET status='succeeded' WHERE task_id=$1", task_id,
            )
            await conn.execute(
                f"UPDATE {pg_env.schema}.skill_commands SET created_at=$2 WHERE command_id=$1",
                task_id, datetime.fromisoformat(at),
            )
        for index in range(102):
            await evolution.save_branch(
                conn, tenant_id="alpha", command_id="past-experience", key=f"experience-window:{index:03d}",
                session_ids=[], result={"notes": []},
            )
        # Several events sharing the same timestamp still require an exact cursor.
        await conn.execute(f"UPDATE {pg_env.schema}.skill_evolution_branches SET created_at=$1",
                           datetime(2026, 1, 5, tzinfo=timezone.utc))
        await evolution.finish(conn, "past-experience", {
            "status": "completed", "candidate_id": "candidate-final",
            "incorporated": {"digest": "references/experience/task.md"},
        })
        await conn.execute(
            f"UPDATE {pg_env.schema}.skill_commands SET finished_at=$1 WHERE command_id='past-experience'",
            datetime(2026, 1, 6, tzinfo=timezone.utc),
        )

    _run(pg_env, "alpha", seed)
    window = "/api/jobs/history?start=2026-01-05&end=2026-01-11"
    page = client.get(window).json()
    assert [item["job_id"] for item in page["jobs"]] == ["past-experience"]
    assert page["jobs"][0]["status"] == "succeeded" and page["jobs"][0]["category"] == "experience"
    assert not client.get("/api/jobs/active").json()["jobs"]
    endpoint = "/api/jobs/past-experience/activity/checkpoints"
    latest = client.get(endpoint).json()
    assert latest["truncated"] and len(latest["events"]) == 100
    assert latest["events"][-1]["candidate"] == "candidate-final"
    assert latest["events"][-1]["files"] == ["references/experience/task.md"]
    first = latest["events"][0]
    older = client.get(endpoint, params={"before_at": first["at"], "before_id": first["id"]}).json()
    assert not older["truncated"] and len(older["events"]) == 3
    assert older["events"][-1]["id"] < first["id"]
