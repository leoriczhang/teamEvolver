"""
Async LLM client — thin wrapper around the ``openai`` SDK.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import math
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from typing import Any, Sequence

from .config import (
    DEFAULT_LLM_API_BASE,
    DEFAULT_LLM_MAX_TOKENS,
    DEFAULT_LLM_MODEL_ID,
    DEFAULT_LLM_TEMPERATURE,
)
from .logging_runtime import event
from .model_quota import (
    AdmissionTicket,
    ModelAdmissionTimeout,
    ModelEndpoint,
    ModelQuota,
    ModelRequestExceedsTPM,
    estimated_tokens,
    throttle_delay,
)
from .observability import (
    langfuse_observation,
    update_langfuse_observation,
)

logger = logging.getLogger(__name__)
_CCR_MODEL_OVERRIDE = "deepseek-v4-flash-ga-260731"


class LLMOverloadedError(RuntimeError):
    pass


class _TenantLLMDispatcher:
    """One execution queue for one tenant's model API, with optional limits."""

    def __init__(self, tenant_id: str) -> None:
        self.tenant_id = tenant_id
        self.concurrency = self.queue_capacity = self.request_timeout = None
        label = re.sub(r"[^a-zA-Z0-9_-]+", "-", tenant_id).strip("-")[:24]
        self._executor = ThreadPoolExecutor(
            max_workers=sys.maxsize,
            thread_name_prefix=f"te-llm-{label or 'default'}",
        )
        self._slots_lock = threading.Lock()
        self._pending_count = 0
        self._active_count = 0
        self._waiters: OrderedDict[ModelEndpoint | None, OrderedDict[AdmissionTicket, None]] = OrderedDict()
        self._quota = ModelQuota()

    def configure(self, concurrency, queue_capacity, request_timeout, *, rpm=None, tpm=None, revision=None) -> None:
        """Resize in place; running HTTP calls continue to consume this budget."""
        with self._slots_lock:
            saved_revision = getattr(self, "_revision", 0)
            if saved_revision and (revision is None or revision <= saved_revision):
                return  # A stale read or new client cannot override live tenant settings.
            if revision is not None or rpm is not None or tpm is not None:
                self._revision = revision or 0
                self._quota.rpm, self._quota.tpm = rpm, tpm
            self.concurrency = concurrency
            self.queue_capacity = queue_capacity
            self.request_timeout = request_timeout
            self._grant_waiters()

    def _has_slot(self):
        return self.concurrency is None or self._active_count < self.concurrency

    def _remove(self, ticket):
        queue = self._waiters.get(ticket.endpoint)
        if queue is not None:
            queue.pop(ticket, None)
            if not queue:
                del self._waiters[ticket.endpoint]

    def _arm(self, ticket, ready_at):
        with self._slots_lock:
            if ticket.armed_at != ready_at or ticket not in self._waiters.get(ticket.endpoint, ()):
                return
            if ticket.timer is not None:
                ticket.timer.cancel()
            ticket.timer = ticket.loop.call_later(max(0, ready_at - time.monotonic()), self._on_due, ticket)

    def _on_due(self, ticket):
        with self._slots_lock:
            ticket.armed_at = None
            self._grant_waiters()

    def _notify(self, ticket, callback, *args):
        try:
            ticket.loop.call_soon_threadsafe(callback, *args)
            return True
        except RuntimeError:  # The caller's loop has already closed.
            self._remove(ticket)
            if ticket.granted:
                self._active_count -= 1
                self._quota.refund(ticket.endpoint, ticket.charge)
            if not ticket.rejected:
                self._pending_count -= 1
            return False

    def _grant_waiters(self):
        now = time.monotonic()
        # Inspect only queue heads. Rotate ready endpoints without bypassing a peer in its own queue.
        gated = set()
        while self._waiters and self._has_slot():
            if len(gated) == len(self._waiters):
                break
            endpoint, queue = next(iter(self._waiters.items()))
            if endpoint in gated:
                self._waiters.move_to_end(endpoint)
                continue
            ticket = next(iter(queue))
            if endpoint is not None and self._quota.tpm and ticket.tokens > self._quota.tpm:
                self._remove(ticket)
                ticket.rejected = True
                self._pending_count -= 1
                self._notify(ticket, ticket.wake)
            elif (ready_at := self._quota.ready_at(endpoint, ticket.tokens, now)) > now:
                if ticket.armed_at != ready_at:
                    ticket.armed_at = ready_at
                    if not self._notify(ticket, self._arm, ticket, ready_at):
                        continue  # Retry the endpoint's next waiter after dropping a dead loop.
                gated.add(endpoint)
                self._waiters.move_to_end(endpoint)
            else:
                self._remove(ticket)
                ticket.granted = True
                ticket.charge = self._quota.charge(endpoint, ticket.tokens, now)
                self._active_count += 1
                self._notify(ticket, ticket.wake)
                if endpoint in self._waiters:
                    self._waiters.move_to_end(endpoint)

    async def acquire(self, endpoint=None, tokens=0):
        with self._slots_lock:
            if self.queue_capacity is not None and self._pending_count >= self.queue_capacity:
                raise LLMOverloadedError(f"LLM queue full for tenant {self.tenant_id!r}; retry later")
            if endpoint is not None and self._quota.tpm and tokens > self._quota.tpm:
                raise ModelRequestExceedsTPM("Model request estimate exceeds configured TE TPM")
            self._pending_count += 1
            now = time.monotonic()
            if not self._waiters and self._has_slot() and self._quota.ready_at(endpoint, tokens, now) <= now:
                self._active_count += 1
                return self._quota.charge(endpoint, tokens, now)
            loop = asyncio.get_running_loop()
            ticket = AdmissionTicket(loop, loop.create_future(), endpoint, tokens)
            self._waiters.setdefault(endpoint, OrderedDict())[ticket] = None
            self._grant_waiters()
        try:
            await ticket.future
            return ticket.charge
        except BaseException:
            with self._slots_lock:
                if ticket.granted:
                    self._active_count -= 1
                    self._quota.refund(endpoint, ticket.charge)
                else:
                    self._remove(ticket)
                if not ticket.rejected:
                    self._pending_count -= 1
                self._grant_waiters()
            if ticket.timer is not None:
                ticket.timer.cancel()
            raise

    def release(self, *, endpoint=None, refund=None, throttle=0):
        with self._slots_lock:
            self._quota.refund(endpoint, refund)
            self._quota.cooldown(endpoint, throttle)
            self._active_count -= 1
            self._pending_count -= 1
            self._grant_waiters()

    async def call(self, func, *, deadline=None, endpoint=None, request_tokens=0, **kwargs):
        queued_at = time.monotonic()
        trace_timing = logger.isEnabledFor(logging.DEBUG)
        try:
            if deadline is not None and deadline <= queued_at:
                raise TimeoutError("LLM deadline expired before HTTP dispatch")
            async with asyncio.timeout(None if deadline is None else deadline - time.monotonic()):
                if endpoint is None:
                    charge = await self.acquire()
                else:
                    charge = await self.acquire(endpoint, request_tokens)
        except (TimeoutError, LLMOverloadedError, ModelRequestExceedsTPM) as exc:
            if trace_timing:
                self._timing(endpoint, queued_at, time.monotonic(), outcome="not_admitted",
                             error_type=type(exc).__name__)
            if isinstance(exc, TimeoutError):
                raise ModelAdmissionTimeout("LLM deadline expired while waiting for admission") from exc
            raise
        admitted_at = time.monotonic()
        loop = asyncio.get_running_loop()
        try:
            context = contextvars.copy_context()
            # Release in the thread even if the caller's event loop has closed.
            def invoke():
                refund, delay = charge, 0
                started_at = time.monotonic()
                error_type = http_status = None
                try:
                    if deadline is not None:
                        import httpx

                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise ModelAdmissionTimeout("LLM request budget exhausted before HTTP dispatch")
                        # Queue time and previous attempts have already consumed
                        # this budget. Never start a fresh 600s request here.
                        kwargs["timeout"] = httpx.Timeout(remaining, connect=min(30.0, remaining))
                    refund = None
                    return context.run(partial(func, **kwargs))
                except Exception as exc:
                    error_type = type(exc).__name__
                    response = getattr(exc, "response", None)
                    http_status = getattr(response, "status_code", None)
                    if endpoint is not None:
                        delay = throttle_delay(response)
                    raise
                finally:
                    finished_at = time.monotonic()
                    self.release(endpoint=endpoint, refund=refund, throttle=delay)
                    if trace_timing:
                        self._timing(endpoint, queued_at, admitted_at, outcome="error" if error_type else "ok",
                                     executor_wait_ms=round((started_at - admitted_at) * 1000, 1),
                                     request_execution_ms=round((finished_at - started_at) * 1000, 1),
                                     error_type=error_type, http_status=http_status)

            future = loop.run_in_executor(self._executor, invoke)
        except BaseException:
            self.release(endpoint=endpoint, refund=charge)
            raise
        # Cancellation cannot free a slot while the synchronous HTTP call is alive.
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            # Observe a late HTTP failure without releasing its occupied slot.
            future.add_done_callback(lambda done: None if done.cancelled() else done.exception())
            raise

    def _timing(self, endpoint, queued_at, admitted_at, **details):
        event(logger, "model.attempt_timing", logging.DEBUG, tenant=self.tenant_id,
              model=endpoint.model if endpoint else None,
              admission_wait_ms=round((admitted_at - queued_at) * 1000, 1), **details)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=True, cancel_futures=False)


_DISPATCHERS: dict[str, _TenantLLMDispatcher] = {}
_DISPATCHERS_LOCK = threading.Lock()


def _current_tenant_id() -> str:
    try:
        from .tenants.registry import current_tenant_id

        return str(current_tenant_id() or "default")
    except Exception:  # noqa: BLE001 - standalone clients use the default queue
        return "default"


def _dispatcher_for(tenant_id: str) -> _TenantLLMDispatcher:
    scope = str(tenant_id or "default").strip() or "default"
    with _DISPATCHERS_LOCK:
        current = _DISPATCHERS.get(scope)
        if current is not None:
            return current
        dispatcher = _TenantLLMDispatcher(scope)
        _DISPATCHERS[scope] = dispatcher
        return dispatcher


def configure_tenant_model_capacity(tenant_id: str, concurrency, queue_capacity, request_timeout=None,
                                    *, rpm=None, tpm=None, revision=None) -> None:
    """Apply live limits to existing clients, including long-running jobs."""
    _dispatcher_for(tenant_id).configure(concurrency, queue_capacity, request_timeout,
                                       rpm=rpm, tpm=tpm, revision=revision)


async def _call_in_pool(func, *, dispatcher=None, **kwargs):
    active = dispatcher or _dispatcher_for(_current_tenant_id())
    return await active.call(func, **kwargs)


def _reset_dispatchers_for_testing() -> None:
    with _DISPATCHERS_LOCK:
        dispatchers = list(_DISPATCHERS.values())
        _DISPATCHERS.clear()
    for dispatcher in dispatchers:
        dispatcher.shutdown()


def _resolve_alias_model(model: str) -> str:
    raw = str(model or "").strip()
    if raw.lower().startswith("ccr/"):
        return _CCR_MODEL_OVERRIDE
    return raw


def _normalize_temperature(model: str, requested: float) -> float:
    resolved = _resolve_alias_model(model)
    normalized = str(resolved or "").strip().lower()
    if normalized in {"kimi-k2.5"}:
        return 1
    return requested


def _usage_details(response: Any) -> dict[str, int]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return {}
    values = {
        "input_tokens": getattr(usage, "prompt_tokens", None),
        "output_tokens": getattr(usage, "completion_tokens", None),
        "total_tokens": getattr(usage, "total_tokens", None),
    }
    return {
        key: int(value)
        for key, value in values.items()
        if isinstance(value, (int, float))
    }


@dataclass
class ChatReceipt:
    """Optional per-call metadata; never holds chat messages or response text."""

    model: str | None = None
    finish_reason: str | None = None
    response_id: str | None = None
    request_id: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    max_output_tokens: int | None = None


class AsyncLLMClient:
    """OpenAI-compatible async chat client.

    All calls are dispatched to a background thread so the event loop stays
    free while the synchronous ``openai`` SDK performs the HTTP round-trip.
    """

    def __init__(
        self,
        api_key: str = "",
        base_url: str = DEFAULT_LLM_API_BASE,
        model: str = DEFAULT_LLM_MODEL_ID,
        max_tokens: int = DEFAULT_LLM_MAX_TOKENS,
        temperature: float = DEFAULT_LLM_TEMPERATURE,
        timeout_seconds: float | None = None,
        connect_timeout_seconds: float = 30.0,
        max_retries: int = 6,
        tenant_id: str = "",
        max_concurrency: int | None = None,
        queue_capacity: int | None = None,
        stage_api_keys: dict[str, str] | None = None,
        fallback_models: Sequence[str] | None = None,
    ) -> None:
        import httpx
        resolved_api_key = (api_key or os.environ.get("OPENAI_API_KEY", "")).strip()
        if resolved_api_key.lower().startswith("bearer "):
            resolved_api_key = resolved_api_key[7:].strip()
        resolved_base = (
            base_url or os.environ.get("OPENAI_BASE_URL", DEFAULT_LLM_API_BASE)
        ).rstrip("/")
        if resolved_base.endswith("/chat/completions"):
            resolved_base = resolved_base[:-len("/chat/completions")]
        self._api_key = resolved_api_key
        self._stage_api_keys = dict(stage_api_keys or {})
        self._base_url = resolved_base
        self._http_timeout = httpx.Timeout(None, connect=max(1.0, float(connect_timeout_seconds)))
        self._client_cache: dict[tuple[str, str], Any] = {}
        self._client_cache_lock = threading.Lock()
        self._client = self._client_for(api_key=resolved_api_key, base_url=resolved_base)
        self.model = model or os.environ.get("EVOLVE_MODEL", DEFAULT_LLM_MODEL_ID)
        self._fallback_models = tuple(dict.fromkeys(
            str(item).strip() for item in (fallback_models or []) if str(item).strip()
        ))
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(1, int(max_retries))
        self.tenant_id = str(tenant_id or _current_tenant_id())
        self._dispatcher = _dispatcher_for(self.tenant_id)
        if max_concurrency is not None or queue_capacity is not None:
            configure_tenant_model_capacity(self.tenant_id, max_concurrency, queue_capacity)

    @property
    def base_url(self) -> str:
        return self._base_url

    def _client_for(self, *, api_key: str, base_url: str):
        """Return a cached OpenAI-compatible client for stage-level overrides."""
        resolved_key = str(api_key or "").strip()
        if resolved_key.lower().startswith("bearer "):
            resolved_key = resolved_key[7:].strip()
        resolved_base = str(base_url or self._base_url).strip().rstrip("/")
        if resolved_base.endswith("/chat/completions"):
            resolved_base = resolved_base[:-len("/chat/completions")]
        cache_key = (resolved_base, resolved_key)
        with self._client_cache_lock:
            client = self._client_cache.get(cache_key)
            if client is not None:
                return client
            import httpx
            from openai import DefaultHttpxClient, OpenAI

            client = OpenAI(
                api_key=resolved_key or "not-configured",
                base_url=resolved_base,
                max_retries=0,
                timeout=self._http_timeout,
                http_client=DefaultHttpxClient(
                    timeout=self._http_timeout,
                    limits=httpx.Limits(max_connections=None, max_keepalive_connections=100),
                ),
            )
            self._client_cache[cache_key] = client
            return client

    async def chat(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        """Send a completion, optionally budgeting queueing, HTTP and retries.

        A timed-out call is retried once per configured fallback model, each with
        its own budget; non-timeout failures keep the existing behaviour.
        """
        budgets = [value for value in (kwargs.pop("total_timeout_seconds", None),
                                       self.timeout_seconds, self._dispatcher.request_timeout)
                   if value is not None]
        budget = min(budgets, key=float) if budgets else None
        requested = kwargs.pop("model", None)
        if budget is None:
            return await self._chat(messages, model=requested, **kwargs)
        seconds = float(budget)
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("total_timeout_seconds must be finite and positive")
        models = list(dict.fromkeys(
            str(item).strip() for item in (requested or self.model, *self._fallback_models)
            if str(item).strip()
        ))
        failure: TimeoutError | None = None
        for model in models:
            # Give the transport a small head start on cleanup. HTTPX timeouts
            # bound I/O phases, not thread lifetime; cancellation retains the slot.
            deadline = time.monotonic() + seconds - min(5.0, seconds * 0.1)
            try:
                async with asyncio.timeout(seconds):
                    return await self._chat(messages, deadline=deadline, model=model, **kwargs)
            except ModelAdmissionTimeout:
                raise  # A saturated local queue is not a failing upstream model.
            except TimeoutError as exc:
                failure = exc
        raise failure or TimeoutError("LLM request budget exhausted")

    async def _chat(self, messages: list[dict[str, str]], *, deadline=None, receipt: ChatReceipt | None = None,
                    **kwargs: Any) -> str:
        stage = kwargs.pop("stage_id", "")
        requested_api_key = str(kwargs.pop("api_key", self._stage_api_keys.get(stage, self._api_key)) or "").strip()
        requested_base_url = str(kwargs.pop("base_url", self._base_url) or "").strip()
        client = self._client_for(
            api_key=requested_api_key,
            base_url=requested_base_url,
        )
        if not requested_api_key:
            raise RuntimeError("LLM API key is not configured")
        trace_name = str(kwargs.pop("trace_name", "") or "").strip()
        trace_tags = [
            str(tag).strip()
            for tag in (kwargs.pop("trace_tags", None) or [])
            if str(tag).strip()
        ]
        trace_metadata = kwargs.pop("trace_metadata", None) or {}
        trace_session_id = str(kwargs.pop("trace_session_id", "") or "").strip()
        trace_user_id = str(kwargs.pop("trace_user_id", "") or "").strip()
        requested_temperature = kwargs.pop("temperature", self.temperature)
        requested_model = _resolve_alias_model(
            str(kwargs.pop("model", self.model) or self.model)
        )
        endpoint = ModelEndpoint.resolve(base_url=requested_base_url or self._base_url, api_key=requested_api_key,
                                         model=requested_model)
        if receipt is not None:
            receipt.model = requested_model
        merged = {
            "model": requested_model,
            "messages": messages,
            "max_completion_tokens": kwargs.pop("max_tokens", self.max_tokens),
            "temperature": _normalize_temperature(
                requested_model,
                requested_temperature,
            ),
            **kwargs,
        }

        # Reasoning models spend the token budget on hidden reasoning before
        # emitting content. When the budget is exhausted mid-reasoning the API
        # returns finish_reason=length with empty content; doubling the budget
        # and retrying lets the model finish reasoning and emit the JSON verdict.
        budget_bumps_left = 3
        budget_ceiling = 131072
        output_cap = max(0, int(os.environ.get("TEAMEVOLVER_LLM_MAX_OUTPUT_TOKENS", "0")))
        if output_cap:
            merged["max_completion_tokens"] = min(int(merged["max_completion_tokens"]), output_cap)
            budget_ceiling = min(budget_ceiling, output_cap)

        # Parameter negotiation has its own small allowance; transport retries
        # still obey max_retries below (including max_retries=1 classifiers).
        for attempt in range(self.max_retries + 2):
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("LLM request budget exhausted before retry")
            if receipt is not None:
                receipt.max_output_tokens = merged.get("max_completion_tokens", merged.get("max_tokens"))
            generation_input: dict[str, Any] = {"messages": messages}
            if merged.get("tools"):
                generation_input["tools"] = merged["tools"]
            observation_metadata = {
                **trace_metadata,
                "component": trace_metadata.get(
                    "component",
                    "teamEvolver.llm",
                ),
                "attempt": attempt + 1,
                "max_retries": self.max_retries,
            }
            with langfuse_observation(
                name=trace_name or "teamEvolver.llm.chat",
                as_type="generation",
                input=generation_input,
                metadata=observation_metadata,
                model=requested_model,
                model_parameters={
                    key: merged[key]
                    for key in ("temperature", "max_completion_tokens")
                    if key in merged
                },
                trace_name=trace_name or "teamEvolver.llm.chat",
                session_id=trace_session_id,
                user_id=trace_user_id,
                tags=["llm", *trace_tags],
            ) as observation:
                try:
                    resp = await _call_in_pool(
                        client.chat.completions.create,
                        dispatcher=self._dispatcher, endpoint=endpoint,
                        request_tokens=estimated_tokens(merged),
                        **({"deadline": deadline} if deadline is not None else {}),
                        **merged,
                    )
                    choice = resp.choices[0]
                    content = choice.message.content or ""
                    finish_reason = getattr(choice, "finish_reason", None)
                    usage = _usage_details(resp)
                    update_langfuse_observation(
                        observation,
                        output=content,
                        usage_details=usage,
                        metadata={
                            "finish_reason": finish_reason,
                            "response_id": getattr(resp, "id", None),
                        },
                    )
                    if (
                        not content.strip()
                        and finish_reason == "length"
                        and budget_bumps_left > 0
                    ):
                        current = int(
                            merged.get("max_completion_tokens")
                            or self.max_tokens
                        )
                        if current < budget_ceiling:
                            merged["max_completion_tokens"] = min(
                                current * 2,
                                budget_ceiling,
                            )
                            budget_bumps_left -= 1
                            continue
                    if receipt is not None:
                        receipt.finish_reason = finish_reason
                        receipt.response_id = getattr(resp, "id", None)
                        receipt.request_id = getattr(resp, "_request_id", None)
                        receipt.input_tokens = usage.get("input_tokens")
                        receipt.output_tokens = usage.get("output_tokens")
                    return content
                except Exception as exc:
                    if isinstance(exc, (LLMOverloadedError, ModelAdmissionTimeout, ModelRequestExceedsTPM)):
                        raise
                    body_text = (
                        getattr(getattr(exc, "response", None), "text", "")
                        or ""
                    )
                    status_code = getattr(
                        getattr(exc, "response", None),
                        "status_code",
                        None,
                    )
                    if (
                        status_code == 400
                        and "max_completion_tokens" in body_text
                        and "max_completion_tokens" in merged
                    ):
                        merged["max_tokens"] = merged.pop("max_completion_tokens")
                        continue
                    if (
                        status_code == 400
                        and "'temperature' is not supported" in body_text
                    ):
                        update_langfuse_observation(
                            observation,
                            level="WARNING",
                            status_message=(
                                "provider rejected temperature; retrying "
                                "without it"
                            ),
                        )
                        merged.pop("temperature", None)
                        continue
                    if (
                        status_code == 400
                        and "Stream must be set to true" in body_text
                    ):
                        content, streamed = await self._chat_via_stream(
                            client, merged, deadline=deadline, endpoint=endpoint,
                        )
                        streamed_usage = streamed.pop("usage")
                        update_langfuse_observation(
                            observation,
                            output=content,
                            usage_details=streamed_usage,
                            metadata={"transport": "stream-fallback", **streamed},
                        )
                        if receipt is not None:
                            for key, value in streamed.items():
                                setattr(receipt, key, value)
                            receipt.input_tokens = streamed_usage.get("input_tokens")
                            receipt.output_tokens = streamed_usage.get("output_tokens")
                        return content
                    if status_code is not None and status_code not in {408, 409, 429} and status_code < 500:
                        raise
                    if attempt < self.max_retries - 1:
                        import random

                        wait = (throttle_delay(getattr(exc, "response", None)) if status_code == 429
                                else min(2**attempt + random.uniform(0, 1), 30))
                        update_langfuse_observation(
                            observation,
                            level="WARNING",
                            status_message=(
                                f"{type(exc).__name__}; retrying in "
                                f"{wait:.1f}s"
                            ),
                        )
                        if status_code != 429:
                            await asyncio.sleep(wait)
                        # Admission owns the 429 cooldown and parks only this endpoint.
                        continue
                    raise
        raise RuntimeError("LLM response remained invalid after retry budget")

    async def _chat_via_stream(self, client: Any, body: dict[str, Any], *, deadline=None, endpoint=None):
        request_body = dict(body)
        request_body["stream"] = True

        def stream(**request_options):
            parts = []
            metadata = {"response_id": None, "request_id": None, "finish_reason": None, "usage": {}}
            with client.chat.completions.create(**{**request_body, **request_options}) as response:
                headers = getattr(getattr(response, "response", None), "headers", {})
                metadata["request_id"] = headers.get("x-request-id")
                for event in response:
                    if deadline is not None and time.monotonic() >= deadline:
                        raise TimeoutError("LLM streaming budget exhausted")
                    metadata["response_id"] = getattr(event, "id", None) or metadata["response_id"]
                    metadata["usage"].update(_usage_details(event))
                    for choice in event.choices:
                        metadata["finish_reason"] = getattr(choice, "finish_reason", None) or metadata["finish_reason"]
                        text = choice.delta.content
                        if text:
                            parts.append(text)
            return "".join(parts), metadata

        return await _call_in_pool(stream, dispatcher=self._dispatcher, endpoint=endpoint,
                                   request_tokens=estimated_tokens(request_body),
                                   **({"deadline": deadline} if deadline is not None else {}))
