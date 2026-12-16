"""Independent Checklist judge and user simulator."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import threading
import time
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError

from teamEvolver.llm import LLMOverloadedError, _dispatcher_for
from teamEvolver.model_quota import (
    ModelAdmissionTimeout,
    ModelEndpoint,
    ModelRequestExceedsTPM,
    estimated_tokens,
)
from teamEvolver.observability.task_logs import record_task_log_from_thread
from teamEvolver.prompt_runtime import selected
from teamEvolver.prompts.replay.continuations import FEEDBACK_RETRY, JSON_SCHEMA_HEADER, JUDGE_RETRY
from teamEvolver.prompts.replay.templates import (
    FEEDBACK_SYSTEM,
    JUDGE_DISCLOSURE_SYSTEM,
    JUDGE_SYSTEM,
    MEDIA_JUDGE_INSTRUCTIONS,
)

from .datasets.historical_inputs import archived_user_text, first_request
from .media_judge import AV_MODEL, MEDIA_MODES, prepare_media
from .policy import normalize_checklist_report, pending_disclosure_items
from .trace_evidence import InvalidTraceSelection, TraceCapacityExceeded, prepare_judge_payload
from .visual_prompt import judge_content

JUDGE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["items", "all_satisfied", "positive_observations", "external_blocked",
                 "blocking_conditions", "rule_violations"],
    "properties": {
        "items": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["id", "satisfied", "status", "evidence"],
            "properties": {"id": {"type": "string"}, "satisfied": {"type": "boolean"},
                           "status": {"enum": ["passed", "failed", "unassessed"]},
                           "evidence": {"type": "string"}},
        }},
        "all_satisfied": {"type": "boolean"},
        "positive_observations": {"type": "array", "items": {"type": "string"}},
        "external_blocked": {"type": "boolean"},
        "blocking_conditions": {"type": "array", "items": {"type": "string"}},
        "rule_violations": {"type": "array", "items": {"type": "string"}},
    },
}
FEEDBACK_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["message", "coverage"],
    "properties": {"message": {"type": "string", "minLength": 1},
                   "coverage": {"type": "array", "items": {
                       "type": "object", "additionalProperties": False, "required": ["id", "quote"],
                       "properties": {"id": {"type": "string"}, "quote": {"type": "string", "minLength": 1}},
                   }}},
}
DISCLOSURE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["ids", "source_turns", "reason"],
    "properties": {
        "ids": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string"}},
        "source_turns": {"type": "array", "uniqueItems": True, "items": {"type": "integer"}},
        "reason": {"type": "string", "minLength": 1},
    },
}

_start_lock = threading.Lock()
_loop: asyncio.AbstractEventLoop | None = None


def _model_loop() -> asyncio.AbstractEventLoop:
    global _loop
    with _start_lock:
        if _loop is None:
            ready = threading.Event()

            def start():
                global _loop
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                _loop = loop
                ready.set()
                loop.run_forever()

            threading.Thread(target=start, name="replay-model-loop", daemon=True).start()
            ready.wait(timeout=5)
            if _loop is None:
                raise RuntimeError("Replay model scheduler unavailable")
    return _loop


class _JudgeFailure(ValueError):
    def __init__(self, origin, reason, **details):
        super().__init__(reason)
        self.origin, self.reason, self.details = origin, reason, details


def _record_judge_failure(exc, settings, *, stage):
    details = {}
    if isinstance(exc, _JudgeFailure):
        origin, reason, details = exc.origin, exc.reason, exc.details
    elif isinstance(exc, InvalidTraceSelection):
        origin, reason = "model_output", "invalid_trace_selection"
    elif isinstance(exc, TraceCapacityExceeded):
        origin, reason = "engineering", "judge_input_too_large"
    elif isinstance(exc, LLMOverloadedError):
        origin, reason = "engineering", "model_queue_full"
    elif isinstance(exc, ModelAdmissionTimeout):
        origin, reason = "engineering", "model_queue_timeout"
    elif isinstance(exc, ModelRequestExceedsTPM):
        origin, reason = "engineering", "model_request_exceeds_tpm"
    elif isinstance(exc, APIStatusError):
        origin, reason = "model_service", "rate_limited" if exc.status_code == 429 else "upstream_http_error"
        details = {"http_status": exc.status_code, "request_id": exc.request_id}
    elif isinstance(exc, APITimeoutError):
        origin, reason = "transport", "model_transport_timeout"
    elif isinstance(exc, APIConnectionError):
        origin, reason = "transport", "model_transport_failed"
    elif isinstance(exc, TimeoutError):
        origin, reason = "unknown", "model_request_timeout"
    else:
        origin, reason = "unknown", "judge_unavailable"
    events = {"model_output": "model.output_invalid", "evidence": "replay.evidence_unavailable"}
    record_task_log_from_thread(
        events.get(origin, "model.request_failed"), "warning", stage=stage,
        failure_origin=origin, reason=reason, model=settings.get("model"),
        error_type=type(exc.__cause__ or exc).__name__, **details,
    )
    # Raw exception strings may contain an upstream body, input or signed URL.
    return reason


def complete_json(
    *, harness: Mapping[str, Any], system: str, payload: dict[str, Any],
    schema: dict[str, Any], temperature: float,
) -> dict[str, Any]:
    """Schedule synchronous callers through the tenant's live model policy."""
    if not harness.get("model") or not harness.get("base_url"):
        raise _JudgeFailure("engineering", "model_config_missing")
    dispatcher = _dispatcher_for(str(harness.get("tenant_id") or "default"))
    limits = [float(value) for value in (harness.get("timeout_seconds"), dispatcher.request_timeout) if value]
    seconds = min(limits) if limits else None
    endpoint = ModelEndpoint.resolve(base_url=harness["base_url"], api_key=harness.get("api_key"),
                                     model=harness["model"])

    def call(*, timeout=None, body):
        import httpx
        from openai import OpenAI

        with OpenAI(
            api_key=str(harness.get("api_key") or "not-configured"),
            base_url=str(harness["base_url"]), timeout=timeout or httpx.Timeout(None, connect=30), max_retries=0,
        ) as client:
            # Ark's default hidden reasoning can spend the whole bounded judge
            # deadline on long tool trajectories. This only affects the judge.
            extra = ({"extra_body": {"thinking": {"type": "disabled"}}}
                     if (urlsplit(str(harness["base_url"])).hostname or "").endswith(".volces.com")
                     and str(harness["model"]).startswith("doubao-") else {})
            result = client.chat.completions.create(**body, **extra)
            choice = result.choices[0] if result.choices else None
            raw = choice.message.content if choice else None
            finish = choice.finish_reason if choice else None
            details = {"finish_reason": finish, "request_id": getattr(result, "_request_id", None)}
            try:
                value = json.loads(raw or "{}")
            except json.JSONDecodeError as exc:
                reason = "output_truncated" if finish == "length" else "invalid_json"
                raise _JudgeFailure("model_output", reason, **details) from exc
            if not isinstance(value, dict):
                raise _JudgeFailure("model_output", "invalid_model_object", **details)
            return value

    # Preparing artifacts can block, but this bridge already runs off the Worker loop.
    # Do it before asking for a model slot so media I/O cannot consume that scarce slot.
    try:
        content = judge_content(payload, harness)
    except Exception as exc:
        raise _JudgeFailure("engineering", "judge_input_preparation_failed") from exc
    if media := harness.get("media_content"):
        content = ([{"type": "text", "text": content}] if isinstance(content, str) else content) + media
    body = {
        "model": harness["model"],
        "messages": [
            {"role": "system", "content": system + JSON_SCHEMA_HEADER + json.dumps(schema)},
            {"role": "user", "content": content},
        ],
        "temperature": temperature,
        "max_tokens": max(1, int(harness.get("max_tokens") or 8192)),
        "response_format": {"type": "json_object"},
    }

    async def run():
        # Leave time for the dispatcher to report an admission deadline before the outer HTTP deadline.
        deadline = time.monotonic() + seconds - min(5.0, seconds * 0.1) if seconds is not None else None
        async with asyncio.timeout(seconds):
            return await dispatcher.call(call, deadline=deadline, endpoint=endpoint,
                                         request_tokens=estimated_tokens(body), body=body)

    try:
        loop = _model_loop()
    except RuntimeError as exc:
        raise _JudgeFailure("engineering", "judge_scheduler_unavailable") from exc
    return asyncio.run_coroutine_threadsafe(run(), loop).result()


def judge_checklist(
    *, harness: Mapping[str, Any], checklist: list[dict[str, Any]],
    interactions: list[dict[str, Any]], messages: list[dict[str, Any]], artifacts: list[Any],
    completion: Callable[..., dict[str, Any]] = complete_json,
) -> dict[str, Any]:
    def ask(group, payload, settings, system):
        expected = {item["id"] for item in group}
        for attempt in range(2):
            raw = completion(
                harness=settings, system=system, temperature=float(settings.get("temperature", 0.0)),
                schema=JUDGE_SCHEMA, payload=payload,
            )
            items = raw.get("items")
            if (
                type(raw.get("all_satisfied")) is bool
                and isinstance(items, list) and len(items) == len(expected)
                and all(isinstance(item, dict) and isinstance(item.get("id"), str)
                        and type(item.get("satisfied")) is bool and isinstance(item.get("evidence"), str)
                        and (("status" not in item and completion is not complete_json)
                             or (item.get("status") in {"passed", "failed", "unassessed"}
                                 and item["satisfied"] == (item["status"] == "passed")))
                        for item in items)
                and {item["id"] for item in items} == expected
                and isinstance(raw.get("positive_observations"), list)
                and all(isinstance(value, str) for value in raw["positive_observations"])
            ):
                return raw
            system += JUDGE_RETRY
        raise _JudgeFailure("model_output", "invalid_checklist_output")

    try:
        expected = {item["id"] for item in checklist}
        if not expected or len(expected) != len(checklist):
            raise _JudgeFailure("engineering", "invalid_judge_input")
        system = str(harness.get("system_prompt") or selected("replay_checklist", JUDGE_SYSTEM))
        regular = [item for item in checklist if item.get("evidence_mode") not in MEDIA_MODES]
        media = [item for item in checklist if item.get("evidence_mode") in MEDIA_MODES]
        evidence = {
            "interactions": [{"user": item["prompt"], "agent": item["response"]} for item in interactions],
            "messages": messages, "artifacts": artifacts,
            "previous_report": harness.get("previous_checklist_report"),
        }
        raw = {"items": [], "positive_observations": []}
        if regular:
            payload = prepare_judge_payload({**evidence, "checklist": regular}, harness, completion)
            raw = ask(regular, payload, harness, system)
        if media:
            media_settings = {**harness, "model": harness.get("media_model") or AV_MODEL}
            try:
                try:
                    proof, attachments = prepare_media(
                        artifacts, evidence["interactions"][-1]["agent"] if interactions else "", harness, media,
                    )
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                    raise _JudgeFailure("evidence", "media_evidence_unavailable") from exc
                av = ask(media, {"checklist": media, "verified_media": proof},
                         {**media_settings, "media_content": attachments},
                         system + MEDIA_JUDGE_INSTRUCTIONS)
                raw["media_evidence"] = {**proof, "model": media_settings["model"],
                                         "check_ids": [item["id"] for item in media]}
                raw["items"].extend(av["items"])
                raw["positive_observations"].extend(av["positive_observations"])
                raw["rule_violations"] = [*raw.get("rule_violations", []), *av.get("rule_violations", [])]
            except (APIError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                reason = _record_judge_failure(exc, media_settings, stage="replay.judge.media")
                raw["items"].extend({"id": item["id"], "status": "unassessed", "satisfied": False,
                                     "evidence": f"成片媒体未能送达裁判：{reason}"} for item in media)
        report = normalize_checklist_report({"checklist_report": raw}, expected_checklist=checklist)
        report["judge"] = "model"
        if type(raw.get("external_blocked", False)) is not bool or any(
            not isinstance(raw.get(k, []), list) or any(not isinstance(v, str) for v in raw[k])
            for k in ("blocking_conditions", "rule_violations") if k in raw
        ):
            raise _JudgeFailure("model_output", "invalid_checklist_output")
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
        reason = _record_judge_failure(exc, harness, stage="replay.judge.checklist")
        report.update(all_satisfied=False, judge="unavailable", error=reason, positive_observations=[])
        return report


def original_user_turns(case, source=None):
    snapshot = (case.get("provenance") or {}).get("session_snapshot") or source or {}
    return [{"turn": i, "query": query} for i, turn in enumerate(snapshot.get("turns") or [], 1)
            if isinstance(turn, Mapping) and (query := first_request(archived_user_text(turn)))]


def _bounded_user_turns(rows):
    """Keep chronological user messages; flag omitted history without breaking message groups."""
    if not rows:
        return {"turns": [], "turns_omitted": 0}
    if sum(len(row["query"]) + 32 for row in rows) <= 48000:
        return {"turns": rows, "turns_omitted": 0}
    first = rows[0]
    if len(first["query"]) > 24000:
        first = {**first, "query": first["query"][:24000], "query_truncated": True}
    remaining = 47968 - len(first["query"])
    selected = []
    for row in reversed(rows[1:]):
        if remaining <= 32:
            break
        if len(row["query"]) > remaining - 32:
            selected.append({**row, "query": row["query"][:remaining - 32], "query_truncated": True})
            break
        selected.append(row)
        remaining -= len(row["query"]) + 32
    return {"turns": [first, *reversed(selected)], "turns_omitted": len(rows) - len(selected) - 1}


def plan_user_followup(
    *, harness, checklist, report, original, interactions, initial_request,
    disclosed_ids=(), completion=complete_json,
):
    """Ask the Judge to group next-turn requirements after all evidence is adjudicated."""
    pending = {item["id"]: item for item in pending_disclosure_items(checklist, report)}
    if not pending:
        raise ValueError("Checklist has no actionable conditions")
    if completion is complete_json and not (harness.get("model") and harness.get("base_url")):
        # Embedded adapters can supply their own Judge without a model config.
        return list(pending.values()), {"mode": "provided_judge", "source_turns": []}
    original_history = _bounded_user_turns(original)
    source_ids = {turn["turn"] for turn in original_history["turns"]}
    payload = {
        "initial_request": initial_request, "original_user_turns": original_history,
        "replayed_user_turns": _bounded_user_turns([
            {"turn": i, "query": item["prompt"]} for i, item in enumerate(interactions, 1)
        ]),
        "latest_response": interactions[-1]["response"][-16000:] if interactions else "",
        "already_disclosed_ids": sorted(disclosed_ids), "pending_ids": list(pending),
        "assessment": [{key: item[key] for key in ("id", "text", "status", "evidence") if key in item}
                       for item in report["items"]],
    }
    from openai import APIError

    for attempt in range(2):
        try:
            plan = completion(harness=harness, system=selected("replay_disclosure", JUDGE_DISCLOSURE_SYSTEM),
                              payload=payload, schema=DISCLOSURE_SCHEMA, temperature=0)
            ids, turns, reason = plan.get("ids"), plan.get("source_turns"), plan.get("reason")
            if (isinstance(ids, list) and ids and all(isinstance(i, str) and i in pending for i in ids)
                    and len(ids) == len(set(ids)) and isinstance(turns, list)
                    and all(type(i) is int and i in source_ids for i in turns) and len(turns) == len(set(turns))
                    and isinstance(reason, str) and reason.strip()):
                return [pending[i] for i in ids], {"mode": "judge", "source_turns": turns, "reason": reason.strip()}
        except (APIError, TimeoutError, ValueError):
            if attempt:
                break
        payload = {**payload, "validation_error": "Choose unique pending_ids and only available original turn numbers."}
    raise ValueError("Judge could not select a valid next user follow-up")


def render_user_feedback(
    *, harness: Mapping[str, Any], response: str, positive_observations: list[str],
    selected_items: list[dict[str, Any]], disclosed_requirements: list[str], round_number: int,
    initial_request: str = "",
    completion: Callable[..., dict[str, Any]] = complete_json,
) -> str:
    payload = {
        "initial_request": initial_request, "latest_response": response,
        "positive_observations": positive_observations,
        "allowed_requirements": [{"id": item["id"], "text": item["text"]} for item in selected_items],
        "request_verifiable_deliverables_for": [
            {"requirement": item["text"], "evidence_mode": item.get("evidence_mode", "artifact")}
            for item in selected_items if item.get("request_evidence")
        ],
        "previously_requested": disclosed_requirements, "interaction_number": round_number,
    }
    selected_ids = {item["id"] for item in selected_items}
    for _ in range(2):
        raw = completion(harness=harness, system=selected("replay_feedback", FEEDBACK_SYSTEM), temperature=0.2,
                         schema=FEEDBACK_SCHEMA, payload=payload)
        message = raw.get("message")
        coverage = raw.get("coverage")
        if not isinstance(message, str) or not message.strip() or len(message) > 24000:
            violation = "invalid user simulator output"
        elif re.search(r"\b(?:checklist|baseline|candidate)\b|评分|评测|第\s*\d+\s*轮", message, re.I):
            violation = "user simulator leaked evaluation terminology"
        elif any(re.search(r"(?<!\w)" + re.escape(str(item["id"])) + r"(?!\w)", message)
                 for item in selected_items):
            violation = "user simulator leaked a requirement ID"
        elif (not isinstance(coverage, list) or len(coverage) != len(selected_ids)
              or not all(isinstance(entry, dict) and isinstance(entry.get("id"), str)
                         and isinstance(entry.get("quote"), str) and entry["quote"].strip()
                         and entry["quote"] in message for entry in coverage)
              or {entry["id"] for entry in coverage} != selected_ids
              or len({entry["quote"].strip() for entry in coverage}) != len(coverage)):
            violation = "user simulator did not cite all selected requirements in its message"
        else:
            return message.strip()
        payload = {**payload, "validation_error": violation,
                   "retry_instruction": FEEDBACK_RETRY}
    raise ValueError(violation)
