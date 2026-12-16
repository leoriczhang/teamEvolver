"""Task diagnostics survive the Worker run and remain scoped to the tenant."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from team_skills.evolution.methodology import MethodologyOutputError, _extract_batch
from teamEvolver.app import create_app
from teamEvolver.llm import AsyncLLMClient
from teamEvolver.observability.task_logs import TaskLogBuffer, TaskLogRepository
from teamEvolver.runtime import build_services
from teamEvolver.runtime.tasks import HandlerResult
from teamEvolver.runtime.worker import process_once
from teamEvolver.tenants.registry import TenantContext
from tests.support.postgres import _run


@pytest.mark.postgres
def test_task_logs_persist_worker_and_model_diagnostics_without_payload(pg_env, monkeypatch):
    logs = TaskLogRepository(pg_env.tx)
    writer = TaskLogBuffer(logs)
    responses = iter([('{"signals": ["private-response"', "length"), ('{"signals": {}}', "stop")])

    def response(request):
        text, reason = next(responses)
        assert b"private-prompt" in request.content
        return httpx.Response(200, headers={"x-request-id": f"req-{reason}"}, json={
            "id": f"resp-{reason}", "object": "chat.completion", "created": 0, "model": "sample-model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": reason}],
            "usage": {"prompt_tokens": 51, "completion_tokens": 28, "total_tokens": 79},
        })

    async def handler(task, services):
        model = AsyncLLMClient(api_key="test", model="sample-model", tenant_id=task.tenant_id)
        with model._client.with_options(http_client=httpx.Client(transport=httpx.MockTransport(response))) as sdk:
            monkeypatch.setattr(model, "_client_for", lambda **kwargs: sdk)
            try:
                with pytest.raises(MethodologyOutputError):
                    await _extract_batch(model, [("private-session-id", 1, "private-prompt", "")])
            finally:
                model._client.close()
        return HandlerResult.fail("invalid_evidence")

    worker = build_services(role="worker", tx=pg_env.tx, handlers={"skill.evolve": handler},
                            extras={"task_log_buffer": writer})

    async def seed(conn):
        await worker.tasks.enqueue(conn, tenant_id="alpha", task_id="evolve:known", kind="skill.evolve")

    _run(pg_env, "alpha", seed)
    async def run():
        writer.start()
        try:
            await process_once(worker, owner_id="test-worker", tenants=("alpha",))
        finally:
            await writer.close()

    pg_env.tx.pool.run(run())

    async def authorize(request, services):
        request.state.console_user = {
            "tenant_id": request.state.tenant.tenant_id,
            "capabilities": ["tenant.manage"] if request.headers.get("x-role") != "member" else ["team.read"],
        }

    services = build_services(role="api", tx=pg_env.tx, extras={"task_logs": logs})
    client = TestClient(create_app(services=services, authorizer=authorize,
                                  tenant_resolver=lambda req: TenantContext(req.headers.get("x-tenant-id", "alpha"))))
    path = "/api/operations/task-logs"
    first = client.get(path, params={"task_id": "evolve:known", "limit": 2})
    assert first.status_code == 200
    page = first.json()
    transition, final_validation = page["items"]
    assert transition["event"] == "worker.task_transition" and transition["details"]["status"] == "failed"
    assert final_validation["details"]["reason"] == "invalid_array_type"
    assert final_validation["details"]["format_attempt"] == 2
    second = client.get(path, params={"task_id": "evolve:known", "limit": 2, "before_id": page["next_cursor"]})
    initial_validation, started = second.json()["items"]
    assert started["event"] == "worker.task_started"
    assert started["details"]["ready_to_claim_ms"] >= 0
    assert transition["details"]["attempt_elapsed_ms"] >= 0
    assert initial_validation["details"] == {
        "stage": "skill.evolution.methodology.signals", "expected_key": "signals", "format_attempt": 1,
        "batch_id": final_validation["details"]["batch_id"], "batch_size": 1,
        "model": "sample-model", "input_tokens": 51, "output_tokens": 28, "max_output_tokens": 65_536,
        "finish_reason": "length", "request_id": "req-length", "response_id": "resp-length",
        "reason": "output_truncated", "validation_error": "invalid_json",
        "output_chars": len('{"signals": ["private-response"'), "parse_position": 31,
    }
    assert "private-" not in first.text + second.text
    assert second.json()["next_cursor"] is None
    assert len(client.get(path, params={"level": "warning"}).json()["items"]) == 1
    assert client.get(path, headers={"x-tenant-id": "beta"}).json()["items"] == []
    assert client.get(path, headers={"x-role": "member"}).status_code == 403

    async def expire(conn):
        await conn.execute(f"UPDATE {pg_env.schema}.task_logs SET occurred_at=now() - interval '15 days'")

    _run(pg_env, "alpha", expire)
    pg_env.tx.pool.run(logs.prune("alpha"))

    async def all_rows(conn):
        return await conn.fetchval(f"SELECT count(*) FROM {pg_env.schema}.task_logs")

    assert _run(pg_env, "alpha", all_rows) == 0


@pytest.mark.postgres
@pytest.mark.parametrize(("mode", "origin", "reason", "http_status"), [
    ("local_queue", "engineering", "model_queue_full", None),
    ("queue_deadline", "engineering", "model_queue_timeout", None),
    ("judge_429", "model_service", "rate_limited", 429),
    ("judge_invalid", "model_output", "invalid_checklist_output", None),
    ("ma_429", "ma_service", "rate_limited", 429),
    ("ma_download_429", "artifact_service", "rate_limited", 429),
])
def test_replay_failures_record_observed_origin(pg_env, monkeypatch, mode, origin, reason, http_status):
    from openai import OpenAI

    from team_replay.judging import judge_checklist
    from teamEvolver.llm import LLMOverloadedError
    from teamEvolver.managed_agents import MAClient, MAError
    from teamEvolver.observability.task_logs import task_log_scope

    task = SimpleNamespace(tenant_id="alpha", task_id="test-replay", kind="skill.validate", attempt=1)
    logs = TaskLogRepository(pg_env.tx)

    def remote(request):
        if mode == "ma_download_429" and request.url.host == "ma.example":
            return httpx.Response(302, headers={"Location": "https://files.example/source?signature=private"})
        if mode in {"ma_429", "ma_download_429", "judge_429"}:
            return httpx.Response(429, headers={"x-request-id": "req-429"}, json={"error": {
                "code": "TooManyRequests", "message": "private-response",
            }})
        if mode in {"local_queue", "queue_deadline"}:
            pytest.fail("The local model queue must reject before HTTP dispatch")
        return httpx.Response(200, json={
            "id": "wrong-checklist", "model": "fixture", "choices": [{"finish_reason": "stop", "message": {
                "content": '{"items": [], "all_satisfied": true, "positive_observations": []}',
            }}],
        })

    def sdk(**kwargs):
        return OpenAI(**kwargs, http_client=httpx.Client(transport=httpx.MockTransport(remote)))

    monkeypatch.setattr("openai.OpenAI", sdk)
    if mode in {"local_queue", "queue_deadline"}:
        async def reject(*args, **kwargs):
            if mode == "queue_deadline":
                await asyncio.Event().wait()
            raise LLMOverloadedError("private-tenant-queue")

        monkeypatch.setattr("teamEvolver.llm._TenantLLMDispatcher.acquire", reject)

    async def attempt():
        writer = TaskLogBuffer(logs)
        writer.start()
        try:
            with task_log_scope(writer, task):
                if mode.startswith("ma_"):
                    transport = httpx.MockTransport(remote)
                    async with MAClient("https://ma.example", "private-key", transport=transport) as ma:
                        with pytest.raises(MAError):
                            if mode == "ma_download_429":
                                await ma.download("skills/bundle")
                            else:
                                await ma.request("GET", "sessions")
                else:
                    report = await asyncio.to_thread(
                        judge_checklist,
                        harness={"base_url": "https://models.example", "model": "fixture", "tenant_id": "alpha",
                                 **({"timeout_seconds": 0.05} if mode == "queue_deadline" else {})},
                        checklist=[{"id": "R1"}], interactions=[], messages=[], artifacts=[],
                    )
                    assert report["judge"] == "unavailable"
        finally:
            await writer.close()
        return await logs.page("alpha", task_id=task.task_id, level=None, days=1, before_id=None, limit=10)

    [row] = pg_env.tx.pool.run(attempt())["items"]
    assert row["details"]["failure_origin"] == origin
    assert row["details"]["reason"] == reason
    assert row["details"].get("http_status") == http_status
    assert ("private-" not in str(row) and "files.example" not in str(row))
    if http_status:
        assert row["details"]["request_id"] == "req-429"
