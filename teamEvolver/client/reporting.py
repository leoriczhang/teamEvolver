"""Skill-triggered Session reporting for Trae and other coding Agents."""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from . import bundles, receipts, transcripts
from .local import ClientError, fingerprint, project_path, project_rule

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


def build_report(raw, *, runtime, project, user, since, known, tool_content, now=None):
    now = time.time() if now is None else now
    rows = _turns(raw, since, now)
    first = rows[0]
    ident = raw.get("session_id")
    if ident is None:
        ident = "te-skill-" + fingerprint(
            runtime, str(project), first["prompt_text"], first["response_text"], first["_started"])[:32]
    elif not isinstance(ident, str) or not SESSION_ID.fullmatch(ident):
        raise ClientError("Report session_id must use letters, digits, dot, underscore, colon or dash")
    for row in rows:
        row.pop("_started", None)
    doc = {
        "schema_version": "teamevolver.agent-session.v2",
        "protocol_version": "2.0",
        "session_id": ident,
        "business_time": first["timestamp"],
        "runtime": {"type": runtime},
        "turns": rows,
    }
    return transcripts.import_envelope(
        doc, user, tool_content, known=known, project=str(project))


def report_session(api, profile, cfg, *, runtime, project, source, now=None):
    """Validate and submit one Skill-selected conversation segment, without prompting."""
    runtimes = configured_runtimes(cfg)
    if runtime not in runtimes:
        raise ClientError(f"Runtime {runtime!r} is not configured in this TE profile")
    mode = ((cfg.get("features") or {}).get("capture") or {}).get("mode")
    if mode != "auto":
        raise ClientError("Skill reporting requires automatic Session reporting; run configure and choose auto")
    project = project_path(Path(project).expanduser())
    rule = project_rule(profile, str(project), runtime=runtime)
    if rule is None:
        raise ClientError("This project is not authorized for automatic reporting")
    _, since = rule
    raw = _read_report(source)
    payload = build_report(
        raw, runtime=runtime, project=project, user=cfg["user_id"], since=since,
        known=bundles.skill_observer(profile), tool_content=cfg.get("tool_content", "text"), now=now)
    _, _, result = api.request("POST", "/ingest_session", body=payload)
    if not isinstance(result, dict) or not result.get("ingestion_id"):
        raise ClientError("TE did not return a Session receipt")
    receipts.journal(profile, cfg, payload, receipt=result)
    return {
        "reported": True,
        "runtime": runtime,
        "project": str(project),
        "session_id": payload["session_id"],
        "turns": len(payload["turns"]),
        "receipt": result,
    }
