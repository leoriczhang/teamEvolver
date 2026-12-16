"""Model admission wakes on slot transfer, not a wall-clock polling tick."""

import asyncio
from collections import deque
from types import SimpleNamespace

import pytest

from teamEvolver import llm


@pytest.mark.asyncio
async def test_model_admission_is_fifo_and_does_not_poll_for_slots(monkeypatch):
    dispatcher = llm._dispatcher_for("event-driven-test")
    dispatcher.configure(1, None, None)
    await dispatcher.acquire()
    arrived, grants, hold, pending = deque(), [], asyncio.Event(), []
    first_grant = asyncio.Event()
    real_sleep = asyncio.sleep

    async def reject_poll(seconds):
        assert seconds == 0, "model queue polled while its slot was occupied"
        await real_sleep(0)

    monkeypatch.setattr(llm.asyncio, "sleep", reject_poll)

    async def wait(name):
        arrived.append(name)
        await dispatcher.acquire()
        grants.append(name)
        first_grant.set()
        try:
            await hold.wait()
        finally:
            dispatcher.release()

    try:
        for name in ("cancelled", "next", "last"):
            pending.append(asyncio.create_task(wait(name)))
            await real_sleep(0)
        assert list(arrived) == ["cancelled", "next", "last"]
        assert not any(task.done() for task in pending)
        pending[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending[0]
        dispatcher.release()
        # A concurrent arrival cannot leapfrog a ticket already granted to a waiter.
        pending.append(asyncio.create_task(wait("new")))
        await asyncio.wait_for(first_grant.wait(), timeout=1)
        assert grants == ["next"]
        hold.set()
        await asyncio.wait_for(asyncio.gather(*pending[1:]), timeout=1)
        assert grants == ["next", "last", "new"]
        assert dispatcher._pending_count == dispatcher._active_count == 0
    finally:
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        llm._reset_dispatchers_for_testing()


@pytest.mark.asyncio
async def test_production_model_transport_has_no_fixed_hundred_connection_ceiling():
    client = llm.AsyncLLMClient(api_key="test", tenant_id="transport-limits")
    try:
        # Verify the effective HTTP pool, not just the logical dispatcher setting.
        pool = client._client._client._transport._pool
        assert pool._max_connections > 1_000_000
        assert pool._max_keepalive_connections < pool._max_connections
    finally:
        client._client.close()
        llm._reset_dispatchers_for_testing()


@pytest.mark.asyncio
async def test_provider_throttle_parks_only_requests_for_the_same_model(monkeypatch):
    import httpx
    from openai import RateLimitError

    first = llm.AsyncLLMClient(api_key="fixture", model="throttled", tenant_id="rate-wait", max_retries=1)
    other = llm.AsyncLLMClient(api_key="fixture", model="available", tenant_id="rate-wait", max_retries=1)
    sent = []

    def rejects(**kwargs):
        sent.append(kwargs["model"])
        response = httpx.Response(429, headers={"Retry-After": "60"}, request=httpx.Request("POST", "http://test"))
        raise RateLimitError("rate limit", response=response, body=None)

    def answer(**kwargs):
        sent.append(kwargs["model"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"),
                                                         finish_reason="stop")], usage=None)

    monkeypatch.setattr(first._client.chat.completions, "create", rejects)
    monkeypatch.setattr(other._client.chat.completions, "create", answer)
    try:
        with pytest.raises(RateLimitError):
            await first.chat([])
        with pytest.raises(TimeoutError):
            await first.chat([], total_timeout_seconds=0.1)
        assert await other.chat([], total_timeout_seconds=1) == "ok"
        assert sent == ["throttled", "available"]
        assert first._dispatcher._pending_count == first._dispatcher._active_count == 0
    finally:
        first._client.close()
        other._client.close()
        llm._reset_dispatchers_for_testing()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["rpm", "tpm"])
async def test_configured_budget_wakes_without_polling_and_does_not_block_another_model(monkeypatch, mode):
    from teamEvolver import model_quota
    from teamEvolver.model_quota import ModelEndpoint

    monkeypatch.setattr(model_quota, "WINDOW_SECONDS", 0.2)
    tenant = "rolling-budget-" + mode
    dispatcher = llm._dispatcher_for(tenant)
    limits = {"rpm": 1} if mode == "rpm" else {"tpm": 10}
    llm.configure_tenant_model_capacity(tenant, 1, None, revision=2, **limits)
    endpoint = ModelEndpoint.resolve(base_url="https://model.test/v3", api_key="fixture", model="full")
    other = ModelEndpoint.resolve(base_url="https://model.test/v3", api_key="fixture", model="other")
    try:
        assert await dispatcher.call(lambda: "first", endpoint=endpoint, request_tokens=6) == "first"
        waiting = asyncio.create_task(dispatcher.call(lambda: "next", endpoint=endpoint, request_tokens=6))
        await asyncio.sleep(0)
        assert not waiting.done()
        assert await dispatcher.call(lambda: "peer", endpoint=other, request_tokens=6) == "peer"
        # An older config read finishing late cannot remove a newer budget.
        llm.configure_tenant_model_capacity(tenant, 1, None, revision=1)
        assert not waiting.done()
        assert await asyncio.wait_for(waiting, timeout=2) == "next"
        if mode == "tpm":
            with pytest.raises(model_quota.ModelRequestExceedsTPM):
                await dispatcher.call(lambda: pytest.fail("must not call provider"), endpoint=other, request_tokens=11)
        assert dispatcher._pending_count == dispatcher._active_count == 0
    finally:
        llm._reset_dispatchers_for_testing()


@pytest.mark.asyncio
async def test_timing_distinguishes_admission_timeout_from_started_model_work(caplog):
    dispatcher = llm._dispatcher_for("timed-model")
    dispatcher.configure(1, None, None)
    caplog.set_level("DEBUG", logger="teamEvolver.llm")
    try:
        await dispatcher.acquire()
        with pytest.raises(llm.ModelAdmissionTimeout):
            await dispatcher.call(lambda: pytest.fail("must not run before admission"),
                                  deadline=llm.time.monotonic() + 0.01)
        dispatcher.release()
        assert await dispatcher.call(lambda: "ok") == "ok"
        waiting, request = [r.fields for r in caplog.records if r.message == "model.attempt_timing"]
        assert waiting["outcome"] == "not_admitted" and "request_execution_ms" not in waiting
        assert request["outcome"] == "ok"
        assert request["admission_wait_ms"] >= 0 and request["request_execution_ms"] >= 0
    finally:
        llm._reset_dispatchers_for_testing()
