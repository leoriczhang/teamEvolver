"""Skill-triggered Session reporting for Trae and other coding Agents."""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

from . import bundles, receipts, transcripts
from .http import ApiError
from .local import (
    ClientError,
    atomic_json,
    automatic_connection,
    config,
    fingerprint,
    profile_key,
    project_path,
    read_json,
)
from .local import automatic_project_rule as project_rule

SESSION_ID = re.compile(r"[A-Za-z0-9._:-]{1,160}")
MAX_REPORT = 8 * 1024 * 1024


def configured_runtimes(cfg):
    runtimes = cfg.get("runtimes") if isinstance(cfg.get("runtimes"), list) else []
    chosen = [runtime for runtime in runtimes if isinstance(runtime, str) and runtime]
    if chosen:
        return chosen
    return [cfg["runtime"]] if isinstance(cfg.get("runtime"), str) and cfg.get("runtime") else []


def _read_report(source):
    if str(source) == "-":
        raw = sys.stdin.read(MAX_REPORT + 1)
    else:
        path = Path(source).expanduser()
        try:
            if not path.is_file():
                raise ClientError("Report file must be a regular JSON file")
            with path.open(encoding="utf-8") as stream:
                raw = stream.read(MAX_REPORT + 1)
        except OSError as exc:
            raise ClientError("Cannot read the Session report file") from exc
    if len(raw) > MAX_REPORT:
        raise ClientError("Session report exceeds the client limit")
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise ClientError("Session report must be valid JSON") from exc
    if not isinstance(value, dict):
        raise ClientError("Session report must be a JSON object")
    return value


def _turns(raw, since, now):
    rows = raw.get("turns")
    if not isinstance(rows, list) or not rows:
        raise ClientError("Session report needs a non-empty turns list")
    normalized = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ClientError(f"Report turn {index} must be an object")
        prompt, answer = row.get("prompt_text"), row.get("response_text")
        if not isinstance(prompt, str) or not prompt.strip() or not isinstance(answer, str) or not answer.strip():
            raise ClientError(f"Report turn {index} needs actual prompt_text and response_text")
        started = transcripts.timestamp(row.get("timestamp")) if row.get("timestamp") else 0
        started = started or now
        if started < since:
            continue
        normalized.append({**row, "timestamp": transcripts.iso(started), "_started": started})
    if not normalized:
        raise ClientError("No completed user/assistant turns after reporting was authorized")
    return normalized


def build_report(raw, *, runtime, project, user, since, known, tool_content, now=None, profile=None):
    now = time.time() if now is None else now
    rows = _turns(raw, since, now)
    first = rows[0]
    ident = raw.get("session_id")
    if runtime == "trae":
        native = os.environ.get("TRAE_CHAT_SESSION_ID")
        if native and ident is not None and ident != native:
            raise ClientError("Report session_id does not match the current TRAE_CHAT_SESSION_ID")
        ident = native or ident
        if not ident:
            raise ClientError("TRAE report requires TRAE_CHAT_SESSION_ID or the original chat session_id")
    if ident is None:
        ident = "te-skill-" + fingerprint(
            runtime, str(project), first["prompt_text"], first["response_text"], first["_started"])[:32]
    elif not isinstance(ident, str) or not SESSION_ID.fullmatch(ident):
        raise ClientError("Report session_id must use letters, digits, dot, underscore, colon or dash")
    for row in rows:
        row.pop("_started", None)
    if runtime == "trae" and profile:
        from . import trae_harness

        try:
            trae_harness.scan(profile, now)
        except (OSError, ValueError):
            pass
        trae_harness.merge_report_turns(profile, ident, rows, tool_content=tool_content)
    if runtime == "doubao-work" and profile:
        from . import doubao_work

        doubao_work.merge_report_turns(profile, ident, rows, project=str(project), tool_content=tool_content)
    doc = {
        "schema_version": "teamevolver.agent-session.v2",
        "protocol_version": "2.0",
        "session_id": ident,
        "business_time": first["timestamp"],
        "runtime": {"type": runtime},
        "turns": rows,
    }
    injected = bundles.injected_skills(profile, runtime=runtime) if profile else None
    return transcripts.import_envelope(
        doc, user, tool_content, known=known, project=str(project), injected=injected)


def report_session(api, profile, cfg, *, runtime, project, source, now=None):
    """Validate and submit one Skill-selected conversation segment, without prompting."""
    runtimes = configured_runtimes(cfg)
    if runtime not in runtimes:
        raise ClientError(f"Runtime {runtime!r} is not configured in this TE profile")
    mode = ((cfg.get("features") or {}).get("capture") or {}).get("mode")
    if mode != "auto":
        raise ClientError("Skill reporting requires automatic Session reporting; run configure and choose auto")
    if runtime in {"workbuddy", "doubao-work"}:
        from . import capture as capture_module
        from . import doubao_work

        if any(Path(root).expanduser().is_dir() for root in capture_module.runtime_roots(runtime)):
            try:
                if runtime == "doubao-work":
                    doubao_work.discover(profile, now or time.time())
                else:
                    capture_module.discover_workbuddy(profile, now or time.time())
            except (OSError, ValueError):
                pass
            raise ClientError(
                f"{runtime} Sessions are captured automatically from local transcripts; skip session report")
    project = project_path(Path(project).expanduser())
    routing = automatic_connection(str(project), runtime=runtime, include=profile)
    if routing["conflicts"]:
        raise ClientError(f"多个 TE 连接的自动上报范围重叠：{', '.join(routing['conflicts'])}，未上报")
    if routing["profile"] and routing["profile"] != profile:
        raise ClientError(f"当前项目的自动上报连接是 {routing['profile']}，未向 {profile} 上报")
    rule = routing["rule"]
    if rule is None:
        raise ClientError("This project is not authorized for automatic reporting")
    _, since = rule
    raw = _read_report(source)
    payload = build_report(
        raw, runtime=runtime, project=project, user=cfg["user_id"], since=since,
        known=bundles.skill_observer(profile), tool_content=cfg.get("tool_content", "text"), now=now,
        profile=profile)
    from .capture import exclusive

    base = profile_key(profile)
    binding = [cfg["url"], cfg["tenant"], cfg["user_id"]]
    pending = base / "report-outbox" / (fingerprint(binding, payload["session_id"]) + ".json")
    with exclusive(base / "report-outbox.lock", wait=True):
        if project_rule(profile, str(project), runtime=runtime) != rule:
            raise ClientError("TE 自动上报目标已变更，未上报")
        atomic_json(pending, {"binding": binding, "project": str(project), "rule": list(rule),
                              "tool_content": cfg.get("tool_content", "text"), "payload": payload})
        try:
            result = _send_report(api, profile, cfg, payload)
        except ApiError as exc:
            if exc.status in {400, 409, 413, 422}:
                pending.unlink()
                raise
            return {"reported": False, "queued": True, "runtime": runtime, "session_id": payload["session_id"],
                    "error": exc.code}
        pending.unlink()
    return {
        "reported": True,
        "runtime": runtime,
        "project": str(project),
        "session_id": payload["session_id"],
        "turns": len(payload["turns"]),
        "receipt": result,
    }


def _send_report(api, profile, cfg, payload):
    result = api.request("POST", "/ingest_session", body=payload)[2]
    if not isinstance(result, dict) or not result.get("ingestion_id"):
        raise ClientError("TE did not return a Session receipt")
    receipts.journal(profile, cfg, payload, receipt=result)
    return result


def retry_reports(profile, api):
    from .capture import exclusive

    base = profile_key(profile)
    if not (base / "report-outbox").exists():
        return {}
    counts = {}
    with exclusive(base / "report-outbox.lock", wait=True):
        for path in (base / "report-outbox").glob("*.json"):
            cfg, item = config(profile), read_json(path)
            payload = item["payload"]
            runtime = payload["runtime"]["type"]
            rule = project_rule(profile, item["project"], runtime=runtime)
            if (item["binding"] != [cfg["url"], cfg["tenant"], cfg["user_id"]]
                    or runtime not in configured_runtimes(cfg) or cfg["features"]["capture"]["mode"] != "auto"
                    or item["tool_content"] != cfg.get("tool_content", "text")
                    or not rule or list(rule) != item["rule"]):
                state = "report_revoked"
            else:
                try:
                    _send_report(api, profile, cfg, payload)
                    state = "report_sent"
                except ApiError as exc:
                    if exc.status not in {400, 409, 413, 422}:
                        counts[exc.code] = counts.get(exc.code, 0) + 1
                        break
                    state = "report_rejected"
                    atomic_json(base / "capture-issues" / path.name, {"runtime": runtime, "state": state,
                                "session_id": payload["session_id"], "error": exc.code, "observed_at": time.time()})
                except (ClientError, OSError):
                    # Keep the exact packet when delivery or receipt persistence is uncertain.
                    counts["report_receipt_unconfirmed"] = counts.get("report_receipt_unconfirmed", 0) + 1
                    continue
            path.unlink()
            counts[state] = counts.get(state, 0) + 1
    return counts
