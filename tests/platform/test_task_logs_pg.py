"""Task diagnostics survive the Worker run and remain scoped to the tenant."""

import httpx
import pytest
from fastapi.testclient import TestClient

from team_skills.evolution.methodology import MethodologyOutputError, _extract_batch
from teamEvolver.app import create_app
from teamEvolver.llm import AsyncLLMClient
from teamEvolver.observability.task_logs import TaskLogRepository
from teamEvolver.runtime import build_services
from teamEvolver.runtime.tasks import HandlerResult
from teamEvolver.runtime.worker import process_once
from teamEvolver.tenants.registry import TenantContext
from tests.support.postgres import _run


@pytest.mark.postgres
def test_task_logs_persist_worker_and_model_diagnostics_without_payload(pg_env, monkeypatch):
    logs = TaskLogRepository(pg_env.tx)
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
                            extras={"task_logs": logs})

    async def seed(conn):
        await worker.tasks.enqueue(conn, tenant_id="alpha", task_id="evolve:known", kind="skill.evolve")

    _run(pg_env, "alpha", seed)
    pg_env.tx.pool.run(process_once(worker, owner_id="test-worker", tenants=("alpha",)))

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
