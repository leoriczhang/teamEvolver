"""Independent Checklist judge and user simulator with bounded model calls."""

from __future__ import annotations

import asyncio
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

from teamEvolver.prompts.replay.continuations import FEEDBACK_RETRY, JSON_SCHEMA_HEADER, JUDGE_RETRY
from teamEvolver.prompts.replay.templates import (
    FEEDBACK_SYSTEM,
    JUDGE_SYSTEM,
)

from .policy import normalize_checklist_report
from .trace_evidence import prepare_judge_payload
from .visual_prompt import judge_content

JUDGE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["items", "all_satisfied", "positive_observations", "external_blocked",
                 "blocking_conditions", "rule_violations"],
    "properties": {
        "items": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["id", "satisfied", "evidence"],
            "properties": {"id": {"type": "string"}, "satisfied": {"type": "boolean"}, "evidence": {"type": "string"}},
        }},
        "all_satisfied": {"type": "boolean"},
        "positive_observations": {"type": "array", "items": {"type": "string"}},
        "external_blocked": {"type": "boolean"},
        "blocking_conditions": {"type": "array", "items": {"type": "string"}},
        "rule_violations": {"type": "array", "items": {"type": "string"}},
    },
}
FEEDBACK_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["message"],
    "properties": {"message": {"type": "string", "minLength": 1}},
}

_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="replay-model")
_submission_slots = threading.BoundedSemaphore(8)
_start_lock = threading.Lock()
_loop: asyncio.AbstractEventLoop | None = None
_semaphore: asyncio.Semaphore | None = None


def _model_loop() -> asyncio.AbstractEventLoop:
    global _loop
    with _start_lock:
        if _loop is None:
            ready = threading.Event()

            def start():
                global _loop, _semaphore
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                _loop = loop
                _semaphore = asyncio.Semaphore(8)
                ready.set()
                loop.run_forever()

            threading.Thread(target=start, name="replay-model-loop", daemon=True).start()
            ready.wait(timeout=5)
            if _loop is None:
                raise RuntimeError("Replay model scheduler unavailable")
    return _loop


def complete_json(
    *, harness: Mapping[str, Any], system: str, payload: dict[str, Any],
    schema: dict[str, Any], temperature: float,
) -> dict[str, Any]:
    """Dedicated executor + process-wide semaphore, with at most eight submissions."""
    if not _submission_slots.acquire(timeout=30):
        raise RuntimeError("Replay model capacity exhausted")
    timeout = max(30, min(600, int(harness.get("timeout_seconds") or 300)))

    def call():
        from openai import OpenAI

        if not harness.get("model") or not harness.get("base_url"):
            raise ValueError("Replay model and base URL must be configured")
        with OpenAI(
            api_key=str(harness.get("api_key") or "not-configured"),
            base_url=str(harness["base_url"]), timeout=timeout, max_retries=0,
        ) as client:
            content = judge_content(payload, harness)
            # Ark's default hidden reasoning can spend the whole bounded judge
            # deadline on long tool trajectories. This only affects the judge.
            extra = ({"extra_body": {"thinking": {"type": "disabled"}}}
                     if (urlsplit(str(harness["base_url"])).hostname or "").endswith(".volces.com")
                     and str(harness["model"]).startswith("doubao-") else {})
            result = client.chat.completions.create(
                model=str(harness["model"]),
                messages=[
                    {"role": "system", "content": system + JSON_SCHEMA_HEADER + json.dumps(schema)},
                    {"role": "user", "content": content},
                ],
                temperature=temperature,
                max_tokens=max(1, int(harness.get("max_tokens") or 8192)),
                response_format={"type": "json_object"},
                **extra,
            )
            value = json.loads(result.choices[0].message.content or "{}")
            if not isinstance(value, dict):
                raise ValueError("model must return a JSON object")
            return value

    async def run():
        async with _semaphore:
            return await asyncio.get_running_loop().run_in_executor(_executor, call)

    try:
        future = asyncio.run_coroutine_threadsafe(run(), _model_loop())
    except BaseException:
        _submission_slots.release()
        raise
    future.add_done_callback(lambda _: _submission_slots.release())
    # Keep the slot until the real network call completes, even if the caller times out.
    return future.result(timeout=timeout + 5)


def judge_checklist(
    *, harness: Mapping[str, Any], checklist: list[dict[str, Any]],
    interactions: list[dict[str, Any]], messages: list[dict[str, Any]], artifacts: list[Any],
    completion: Callable[..., dict[str, Any]] = complete_json,
) -> dict[str, Any]:
    try:
        expected = {item["id"] for item in checklist}
        if not expected or len(expected) != len(checklist):
            raise ValueError("Checklist must contain unique nonempty requirements")
        system = str(harness.get("system_prompt") or JUDGE_SYSTEM)
        payload = prepare_judge_payload({
                "checklist": checklist,
                "interactions": [{"user": item["prompt"], "agent": item["response"]} for item in interactions],
                "messages": messages, "artifacts": artifacts,
                "previous_report": harness.get("previous_checklist_report"),
        }, harness, completion)
        for attempt in range(2):
            raw = completion(
                harness=harness, system=system, temperature=float(harness.get("temperature", 0.0)),
                schema=JUDGE_SCHEMA, payload=payload,
            )
            items = raw.get("items")
            if (
                type(raw.get("all_satisfied")) is bool
                and isinstance(items, list) and len(items) == len(expected)
                and all(isinstance(item, dict) and isinstance(item.get("id"), str)
                        and type(item.get("satisfied")) is bool and isinstance(item.get("evidence"), str)
                        for item in items)
                and {item["id"] for item in items} == expected
                and isinstance(raw.get("positive_observations"), list)
                and all(isinstance(value, str) for value in raw["positive_observations"])
            ):
                break
            if attempt:
                raise ValueError("invalid Checklist judge output")
            system += JUDGE_RETRY
        report = normalize_checklist_report({"checklist_report": raw}, expected_checklist=checklist)
        report["judge"] = "model"
        if type(raw.get("external_blocked", False)) is not bool or any(
            not isinstance(raw.get(k, []), list) or any(not isinstance(v, str) for v in raw[k])
            for k in ("blocking_conditions", "rule_violations") if k in raw
        ):
            raise ValueError("Invalid blocking conditions")
        # A downstream issue can be evidence for a passed item, but cannot
        # block this run once every required item is evidenced as complete.
        blocked = raw.get("external_blocked", False) and not report["all_satisfied"]
        report.update(
            external_blocked=blocked,
            blocking_conditions=(raw.get("blocking_conditions") or []) if blocked else [],
            rule_violations=raw.get("rule_violations") or [],
        )
        if report["satisfied_count"] == 0:
            report["positive_observations"] = []
        return report
    except Exception as exc:
        report = normalize_checklist_report({"checklist_report": {}}, expected_checklist=checklist)
        report.update(all_satisfied=False, judge="unavailable", error=str(exc), positive_observations=[])
        return report


def render_user_feedback(
    *, harness: Mapping[str, Any], response: str, positive_observations: list[str],
    selected_items: list[dict[str, Any]], disclosed_requirements: list[str], round_number: int,
    initial_request: str = "",
    completion: Callable[..., dict[str, Any]] = complete_json,
) -> str:
    payload = {
        "initial_request": initial_request, "latest_response": response,
        "positive_observations": positive_observations,
        "allowed_requirements": [item["text"] for item in selected_items],
        "previously_requested": disclosed_requirements, "interaction_number": round_number,
    }
    for _ in range(2):
        raw = completion(harness=harness, system=FEEDBACK_SYSTEM, temperature=0.2,
                         schema=FEEDBACK_SCHEMA, payload=payload)
        message = raw.get("message")
        if not isinstance(message, str) or not message.strip() or len(message) > 8000:
            violation = "invalid user simulator output"
        elif re.search(r"\b(?:checklist|baseline|candidate)\b|评分|评测|第\s*\d+\s*轮", message, re.I):
            violation = "user simulator leaked evaluation terminology"
        elif any(re.search(r"(?<!\w)" + re.escape(str(item["id"])) + r"(?!\w)", message)
                 for item in selected_items):
            violation = "user simulator leaked a requirement ID"
        else:
            return message.strip()
        payload = {**payload, "validation_error": violation,
                   "retry_instruction": FEEDBACK_RETRY}
    raise ValueError(violation)
