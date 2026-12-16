"""MA ranges traverse the existing mandatory Worker chain with PostgreSQL."""

import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest

from session_ingestion.handlers import SessionIngestionDeps
from session_ingestion.repository import SessionIngestionRepository
from session_ingestion.stages import SessionStages
from team_ma.commands import enqueue
from team_ma.repository import MARepository
from team_ma.schemas import validate_config
from teamEvolver.app import build_role_services
from teamEvolver.config import TeamEvolverConfig
from teamEvolver.managed_agents import MAClient
from teamEvolver.runtime import process_once
from teamEvolver.security import SecretBox, SecretRepository

pytestmark = pytest.mark.postgres


def test_child_trajectory_mandatory_stages_restart_dedup_and_old_idle_resume(pg_env):
    repo = MARepository(pg_env.tx)
    secrets = SecretRepository(pg_env.tx, SecretBox("test-key"))
    timestamp = datetime.now(timezone.utc).isoformat()
    count = [1]
    reviewed = []

    def respond(request):
        path = request.url.path.removeprefix("/api/v3/")
        if path == "sessions":
            return httpx.Response(200, json={"data": []})  # only known historical Sessions
        if path.startswith("agents/"):
            return httpx.Response(200, json={"id": "root", "version": 1, "skills": [], "tools": []})
        if path.endswith("/threads"):
            return httpx.Response(200, json={"data": [{"id": "main-thread", "status": "idle"},
                                                       {"id": "child", "status": "idle"}]})
        if "/threads/child/events" in path:
            return httpx.Response(200, json={"data": [{
                "id": "child-tool", "type": "agent.tool_use", "name": "read",
                "input": {"path": "/skills/skill-note/SKILL.md"}, "processed_at": timestamp,
            }]})
        if path.endswith("/events"):
            events = []
            for index in range(count[0]):
                events.extend([
                    {"id": f"u{index}", "type": "user.message", "processed_at": timestamp,
                     "content": [{"type": "text", "text": "Write a useful note"}]},
                    {"id": f"t{index}", "type": "session.thread_status_running", "session_thread_id": "main-thread",
                     "processed_at": timestamp},
                    {"id": f"a{index}", "type": "agent.message", "processed_at": timestamp,
                     "session_thread_id": "main-thread", "content": [{"type": "text", "text": "A complete note"}]},
                    {"id": f"e{index}", "type": "session.status_idle", "processed_at": timestamp,
                     "stop_reason": {"type": "end_turn"}},
                ])
            return httpx.Response(200, json={"data": events})
        if path.startswith("sessions/"):
            return httpx.Response(200, json={
                "id": path.split("/")[1], "status": "idle", "tags": [{"key": "te-user", "value": "employee42"}],
                "title": "Write a useful note across rounds",
                "agent": {"type": "agent", "id": "root", "version": 1},
                "environment": {"id": "env", "config": {"type": "cloud"}},
            })
        raise AssertionError(path)

    def worker():
        services = build_role_services(role="worker", tx=pg_env.tx, config=TeamEvolverConfig())
        services.extras["secret_repo"] = secrets
        services.extras["ma_client_factory"] = lambda url, key: MAClient(
            url, key, transport=httpx.MockTransport(respond),
        )

        async def split(session):
            assert session["runtime"]["agent_graph"]["agents"]["root"]["version"] == 1
            return [session]

        async def analyze(session):
            reviewed.append(session)
            session.update(value_judge={"decision": "valuable"}, _judge_scores={"overall_score": 8})
            return {"decision": "valuable"}

        async def trace(session):
            return {"analyzed": True}

        payloads = services.extras["session_payloads"]
        services.extras["session_ingestion"] = SessionIngestionDeps(
            payloads=payloads, stage_runner=SessionStages(payloads, split, analyze, trace),
        )
        return services

    async def run():
        services = worker()
        async with pg_env.tx.tenant_tx("alpha") as conn:
            ma = await secrets.store(conn, tenant_id="alpha", plaintext="ark")
            token = await secrets.store(conn, tenant_id="alpha", plaintext="tevt_test")
            config = validate_config({
                "display_name": "Generic", "entry_agent_id": "root", "environment_id": "env",
                "default_user_id": "fallback", "ma_secret_ref": ma.ref, "tenant_token_ref": token.ref,
            })
            await repo.save(conn, tenant_id="alpha", connection_id="connection", config=config)
            await repo.status(conn, "connection", "ready")
            await repo.bind(conn, tenant_id="alpha", connection_id="connection", kind="skill", name="note-craft",
                            record={"id": "skill-note", "agents": ["root"]})
            # More than a page of known idle Sessions, all absent from the fresh remote list.
            for index in range(51):
                await repo.save_cursor(conn, tenant_id="alpha", connection_id="connection",
                                       session_id=f"historical-{index:03}", record={"status": "idle"})
            await enqueue(conn, services, tenant_id="alpha", connection_id="connection", kind="ma.collect",
                          operation_id="collect")
        for _ in range(3):
            await process_once(services, owner_id="collector", tenants=("alpha",), kinds=("ma.collect",))
        async with pg_env.tx.tenant_tx("alpha") as conn:
            cursors = await repo.cursors(conn, "connection")
            assert len(cursors) == 51 and all(c["record"].get("range_id") for c in cursors)
        services = worker()  # fresh container, persisted payloads and checkpoints survive
        while await process_once(services, owner_id="restarted", tenants=("alpha",),
                                kinds=("session.normalize", "session.split", "session.analyze", "session.archive")):
            pass
        assert len(reviewed) == 51
        assert reviewed[0]["runtime_context"]["user_attribution"] == "tag"
        assert reviewed[0]["title"] == "Write a useful note across rounds"
        assert reviewed[0]["turns"][0]["used_skills"] == ["note-craft"]
        assert reviewed[0]["runtime_context"]["root_thread_id"] == "main-thread"
        assert reviewed[0]["turns"][0]["response_text"] == "A complete note"
        ingestion = SessionIngestionRepository(pg_env.tx)
        async with pg_env.tx.tenant_tx("alpha") as conn:
            cursor = await repo.cursor(conn, "connection", "historical-050")
            ingestion_id = cursor["record"]["job_id"].removesuffix(":session.normalize")
            stages = await ingestion.succeeded_stages(conn, ingestion_id=ingestion_id)
            assert stages == {"normalize", "split", "analyze", "trace_analyze", "archive"}
            await enqueue(conn, services, tenant_id="alpha", connection_id="connection", kind="ma.collect",
                          body={"session_ids": ["historical-050"]}, operation_id="duplicate")
        await process_once(services, owner_id="collector", tenants=("alpha",), kinds=("ma.collect",))
        async with pg_env.tx.tenant_tx("alpha") as conn:
            assert (await repo.operation(conn, "duplicate"))["result"]["counts"] == {"unchanged": 1}
            legacy = dict((await repo.cursor(conn, "connection", "historical-050"))["record"])
            legacy.pop("formal_session_id")
            await repo.save_cursor(
                conn, tenant_id="alpha", connection_id="connection",
                session_id="historical-050", record=legacy,
            )
            await enqueue(
                conn, services, tenant_id="alpha", connection_id="connection", kind="ma.collect",
                body={"session_ids": ["historical-050"]}, operation_id="legacy-range-migration",
            )
        await process_once(services, owner_id="collector", tenants=("alpha",), kinds=("ma.collect",))
        while await process_once(services, owner_id="legacy-stages", tenants=("alpha",),
                                 kinds=("session.normalize", "session.split", "session.analyze",
                                        "session.archive")):
            pass
        async with pg_env.tx.tenant_tx("alpha") as conn:
            assert (await repo.operation(conn, "legacy-range-migration"))["result"]["counts"] == {"accepted": 1}
        count[0] = 2  # the same old idle Session resumes with another interaction
        async with pg_env.tx.tenant_tx("alpha") as conn:
            await enqueue(conn, services, tenant_id="alpha", connection_id="connection", kind="ma.collect",
                          body={"session_ids": ["historical-050"]}, operation_id="resumed")
        await process_once(services, owner_id="collector", tenants=("alpha",), kinds=("ma.collect",))
        while await process_once(services, owner_id="resumed-stages", tenants=("alpha",),
                                 kinds=("session.normalize", "session.split", "session.analyze",
                                        "session.archive")):
            pass
        async with pg_env.tx.tenant_tx("alpha") as conn:
            resumed = await repo.cursor(conn, "connection", "historical-050")
            assert resumed["record"]["end_event_id"] == "e1"
            assert resumed["record"]["range_id"] != cursor["record"]["range_id"]
            formal = await conn.fetch(
                f"SELECT session_id,meta FROM {pg_env.schema}.sessions "
                "WHERE meta->>'ma_parent_session_id'='historical-050'",
            )
            assert len(formal) == 1
            meta = json.loads(formal[0]["meta"]) if isinstance(formal[0]["meta"], str) else formal[0]["meta"]
            assert meta["num_turns"] == 2
    asyncio.run(run())


@pytest.mark.parametrize("status", [404, 403, 503])
def test_one_unavailable_session_does_not_poison_batch_but_auth_errors_propagate(pg_env, status):
    repo = MARepository(pg_env.tx)
    services = build_role_services(role="worker", tx=pg_env.tx, config=TeamEvolverConfig())
    secrets = SecretRepository(pg_env.tx, SecretBox("test-key"))
    services.extras["secret_repo"] = secrets

    def response(request):
        if request.url.path.endswith("/sessions/deleted"):
            return httpx.Response(status, json={"error": {"code": "SessionUnavailable"}})
        if request.url.path.endswith("/sessions/healthy"):
            return httpx.Response(200, json={"id": "healthy", "status": "running"})
        return httpx.Response(200, json={"data": []})
    services.extras["ma_client_factory"] = lambda url, key: MAClient(
        url, key, transport=httpx.MockTransport(response))

    async def run():
        async with pg_env.tx.tenant_tx("alpha") as conn:
            secret = await secrets.store(conn, tenant_id="alpha", plaintext="test")
            config = validate_config({
                "display_name": "Notes", "entry_agent_id": "root", "environment_id": "env",
                "default_user_id": "operator", "ma_secret_ref": secret.ref, "tenant_token_ref": secret.ref,
            })
            await repo.save(conn, tenant_id="alpha", connection_id="one", config=config)
            await repo.status(conn, "one", "ready")
            await repo.save_cursor(conn, tenant_id="alpha", connection_id="one", session_id="deleted",
                                   record={"range_id": "preserved"})
            await enqueue(conn, services, tenant_id="alpha", connection_id="one", kind="ma.collect",
                          operation_id="collect", body={"session_ids": ["deleted", "healthy"]})
        await process_once(services, owner_id="worker", tenants=["alpha"], kinds=["ma.collect"])
        async with pg_env.tx.tenant_tx("alpha") as conn:
            row = await services.tasks.get(conn, task_id="collect")
            if status == 404:
                assert row["status"] == "succeeded"
                assert (await repo.operation(conn, "collect"))["result"]["counts"] == {"unavailable": 1, "active": 1}
                cursor = (await repo.cursor(conn, "one", "deleted"))["record"]
                assert cursor["range_id"] == "preserved" and cursor["status"] == "unavailable"
            else:
                assert row["status"] == ("failed" if status == 403 else "retry_wait")
    asyncio.run(run())


def test_collection_yields_to_same_connection_work_and_resumes_the_frozen_page(pg_env):
    repo = MARepository(pg_env.tx)
    secrets = SecretRepository(pg_env.tx, SecretBox("test-key"))
    timestamp = datetime.now(timezone.utc).isoformat()
    first_session_started, let_first_session_return = asyncio.Event(), asyncio.Event()
    page_reads, completed = [], []

    async def respond(request):
        path = request.url.path.removeprefix("/api/v3/")
        root = request.url.params.get("agent_id")
        if path == "sessions":
            if request.url.params.get("order") == "desc" or root == "other-root":
                return httpx.Response(200, json={"data": []})
            page_reads.append("collection page")
            ids = ["a", "b", "c"] if len(page_reads) == 1 else ["newer-session", "a", "b"]
            return httpx.Response(200, json={"data": [{"id": sid, "created_at": timestamp} for sid in ids]})
        if path == "agents/root":
            completed.append("reconcile")
            return httpx.Response(200, json={"id": "root", "version": 1, "tools": [], "skills": []})
        if path in {"sessions/a", "sessions/b", "sessions/c"}:
            completed.append(path.split("/")[1])
            if path == "sessions/a":
                first_session_started.set()
                await let_first_session_return.wait()
            return httpx.Response(200, json={"id": path.split("/")[1], "status": "running"})
        if path.endswith(("/events", "/threads")):
            return httpx.Response(200, json={"data": []})
        raise AssertionError(path)

    def worker():
        services = build_role_services(role="worker", tx=pg_env.tx, config=TeamEvolverConfig())
        services.extras.update(secret_repo=secrets, ma_client_factory=lambda url, key: MAClient(
            url, key, transport=httpx.MockTransport(respond),
        ))
        return services

    async def run():
        services = worker()
        for tenant, connection, root in [("alpha", "one", "root"), ("beta", "one", "other-root")]:
            async with pg_env.tx.tenant_tx(tenant) as conn:
                secret = await secrets.store(conn, tenant_id=tenant, plaintext="fixture")
                cfg = validate_config({"display_name": "Fixture", "entry_agent_id": root, "environment_id": "env",
                                       "ma_secret_ref": secret.ref, "tenant_token_ref": secret.ref})
                await repo.save(conn, tenant_id=tenant, connection_id=connection, config=cfg)
                await repo.status(conn, connection, "ready")
                await repo.save_release(conn, tenant_id=tenant, connection_id=connection, release_id="initial",
                                        manifest_hash="initial", record={}, status="applied")
                await enqueue(conn, services, tenant_id=tenant, connection_id=connection, kind="ma.collect",
                              operation_id="collect")
        first = asyncio.create_task(process_once(services, owner_id="collector", tenants=("alpha",)))
        try:
            await asyncio.wait_for(first_session_started.wait(), timeout=5)
            async with pg_env.tx.tenant_tx("alpha") as conn:
                await enqueue(conn, services, tenant_id="alpha", connection_id="one", kind="ma.reconcile",
                              operation_id="sync")
            assert await process_once(services, owner_id="other-tenant", tenants=("beta",))
            # One contention race may park the peer, but it must not repeatedly claim while the lease is held.
            await process_once(services, owner_id="sync-worker", tenants=("alpha",))
            async with pg_env.tx.tenant_tx("alpha") as conn:
                await conn.execute(f"UPDATE {pg_env.schema}.worker_tasks SET available_at=now() WHERE task_id='sync'")
            assert await process_once(services, owner_id="sync-worker", tenants=("alpha",)) is None
            assert completed == ["a"]
        finally:
            let_first_session_return.set()
            await asyncio.wait_for(first, timeout=5)
        async with pg_env.tx.tenant_tx("alpha") as conn:
            row = await services.tasks.get(conn, task_id="collect")
            assert row["status"] == "retry_wait" and row["attempt"] == 0
            assert (await repo.operation(conn, "collect"))["result"] is None
        assert completed == ["a"]
        second = await process_once(worker(), owner_id="sync-worker", tenants=("alpha",))
        assert second and second.task_id == "sync"
        async with pg_env.tx.tenant_tx("alpha") as conn:
            await conn.execute(f"UPDATE {pg_env.schema}.worker_tasks SET available_at=now() WHERE task_id='collect'")
        resumed = await process_once(worker(), owner_id="replacement", tenants=("alpha",))
        assert resumed and resumed.task_id == "collect"
        async with pg_env.tx.tenant_tx("alpha") as conn:
            assert (await repo.operation(conn, "collect"))["result"]["counts"] == {"active": 3}
            assert (await services.tasks.get(conn, task_id="collect"))["status"] == "succeeded"
        assert completed == ["a", "reconcile", "b", "c"] and len(page_reads) == 1

    asyncio.run(run())
