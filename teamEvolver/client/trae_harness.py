"""Capture Trae CN harness turn events so tool calls survive Session reporting.

Trae's persistent Session store is an encrypted SQLite database; the only
plaintext record of tool calls is the per-turn harness event log under
``~/.trae-cn-server/.install-tmp/ai-agent-*/harness/stable/<session>/``. That
log is transient (removed once the turn is no longer active), so the worker
scans it incrementally and keeps a small per-turn record for later reports.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .local import (
    atomic_json,
    capture_global_policy,
    capture_policy,
    profile_key,
    read_json,
    runtime_capture_policy,
)
from .transcripts import clean, obj, timestamp

SESSION_ID = re.compile(r"[A-Za-z0-9._-]{1,160}")
EVENTS_NAME = re.compile(r"([A-Za-z0-9._-]{1,160})\.events\.jsonl")
MAX_READ = 8 * 1024 * 1024
MAX_RESULT = 60_000
MAX_TURNS = 400
TURN_TTL = 14 * 24 * 60 * 60
_MATCH_WINDOW = 24 * 60 * 60


def harness_roots():
    override = os.environ.get("TRAE_HARNESS_ROOT")
    if override:
        return [Path(override).expanduser()]
    home = Path.home()
    bases = [
        home / ".trae-cn-server",
        home / "Library" / "Application Support" / "Trae CN" / ".trae-cn-server",
        home / "Library" / "Application Support" / "Trae CN",
    ]
    roots = set()
    for base in bases:
        for pattern in (".install-tmp/ai-agent-*/harness/stable", "ai-agent/harness/stable"):
            try:
                roots.update(p.resolve() for p in base.glob(pattern) if p.is_dir() and not p.is_symlink())
            except OSError:
                continue
    return sorted(roots, key=str)


def _authorized(profile):
    try:
        cfg = read_json(profile_key(profile) / "config.json", {})
        runtimes = cfg.get("runtimes") if isinstance(cfg, dict) and isinstance(cfg.get("runtimes"), list) else []
        if isinstance(cfg, dict) and "trae" not in runtimes and cfg.get("runtime") != "trae":
            return False
        if capture_global_policy(profile).get("trae") is not None:
            return True
        if runtime_capture_policy(profile).get("trae"):
            return True
        return bool(capture_policy(profile))
    except (OSError, ValueError):
        return False


def _store_dir(profile):
    return profile_key(profile) / "trae-turns"


def _state_path(profile):
    return profile_key(profile) / "trae-harness.json"


def _turn_path(profile, session_id, turn_id):
    return _store_dir(profile) / session_id / f"{turn_id}.json"


def _read_turn(profile, session_id, turn_id):
    value = read_json(_turn_path(profile, session_id, turn_id))
    return value if isinstance(value, dict) else None


def _write_turn(profile, record):
    session_id, turn_id = record.get("session_id"), record.get("turn_id")
    if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
        return
    if not isinstance(turn_id, str) or not SESSION_ID.fullmatch(turn_id):
        return
    atomic_json(_turn_path(profile, session_id, turn_id), record)


def _stored_result(value):
    if not isinstance(value, dict):
        text = json.dumps(value, ensure_ascii=False, default=str)
        return {"status": "", "error_message": "", "data": {"text": text[:MAX_RESULT]}}
    result = {"status": value.get("status"), "error_message": value.get("error_message")}
    data = value.get("data")
    text = json.dumps(data, ensure_ascii=False, default=str)
    result["data"] = data if len(text) <= MAX_RESULT else {"text": text[:MAX_RESULT]}
    return result


def _call_record(info):
    ident = str(info.get("id") or "").strip()
    name = str(info.get("name") or "").strip()
    if not ident or not name:
        return None
    params = info.get("params")
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            pass
    raw_result = info.get("result")
    return {"id": ident, "name": name, "params": params if params is not None else {},
            "result": None if raw_result is None else _stored_result(raw_result)}


def _merge_call(old, new):
    changed = False
    if new.get("result") is not None and new["result"] != old.get("result"):
        old["result"] = new["result"]
        changed = True
    if new.get("params") and new["params"] != old.get("params"):
        old["params"] = new["params"]
        changed = True
    if new.get("name") and new["name"] != old.get("name"):
        old["name"] = new["name"]
        changed = True
    return changed


def _prompts(data):
    context = obj(data.get("user_message_context"))
    parsed = context.get("parsed_query")
    if isinstance(parsed, list):
        rows = [item.strip() for item in parsed if isinstance(item, str) and item.strip()]
        if rows:
            return rows
    query = context.get("query")
    if isinstance(query, str):
        try:
            parts = json.loads(query)
        except ValueError:
            return []
        texts = []
        for part in parts if isinstance(parts, list) else []:
            block = obj(part.get("data")) if isinstance(part, dict) else {}
            content = block.get("content")
            if isinstance(content, str) and content.strip():
                texts.append(content.strip())
        return texts
    return []


def _ingest(profile, session_id, filename, chunk):
    turn_id = EVENTS_NAME.fullmatch(filename).group(1)
    record = _read_turn(profile, session_id, turn_id) or {
        "session_id": session_id, "turn_id": turn_id, "created_at_ms": None, "prompts": [], "tool_calls": [],
    }
    calls = [item for item in record.get("tool_calls") or [] if isinstance(item, dict) and item.get("id")]
    order = {item["id"]: item for item in calls}
    changed = False
    for line in chunk.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except (ValueError, TypeError):
            continue
        wire = obj(event.get("wire")) if isinstance(event, dict) else {}
        kind, data = str(wire.get("event_type") or ""), obj(wire.get("data"))
        if kind == "metadata":
            if data.get("turn_id") and record.get("turn_id") != str(data["turn_id"]):
                record["turn_id"] = str(data["turn_id"])
                changed = True
            if data.get("created_at") and not record.get("created_at_ms"):
                record["created_at_ms"] = data["created_at"]
                changed = True
            prompts = _prompts(data)
            if prompts and not record.get("prompts"):
                record["prompts"] = prompts
                changed = True
        elif kind == "plan_item":
            info = obj(data.get("tool_call_info"))
            new = _call_record(info) if info else None
            if new is None:
                continue
            old = order.get(new["id"])
            if old is None:
                order[new["id"]] = new
                calls.append(new)
                changed = True
            elif _merge_call(old, new):
                changed = True
    if changed:
        record["tool_calls"] = calls
        _write_turn(profile, record)


def scan(profile, now=None):
    """Incrementally ingest new harness events; returns counters for the worker."""
    now = time.time() if now is None else now
    if not _authorized(profile):
        return {}
    state_path = _state_path(profile)
    state = read_json(state_path, {})
    if not isinstance(state, dict):
        state = {}
    seen, scanned, dropped = set(), 0, 0
    for root in harness_roots():
        try:
            folders = list(root.iterdir())
        except OSError:
            continue
        for folder in folders:
            if not folder.is_dir() or folder.is_symlink() or not SESSION_ID.fullmatch(folder.name):
                continue
            try:
                files = [p for p in folder.iterdir()
                         if p.is_file() and not p.is_symlink() and EVENTS_NAME.fullmatch(p.name)]
            except OSError:
                continue
            for path in files:
                key = str(path)
                seen.add(key)
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                saved = state.get(key) if isinstance(state.get(key), dict) else {}
                offset = int(saved.get("offset") or 0)
                if offset > size:
                    offset = 0
                if offset == size:
                    continue
                try:
                    with path.open("rb") as stream:
                        stream.seek(offset)
                        data = stream.read(MAX_READ)
                except OSError:
                    continue
                end = data.rfind(b"\n")
                if end < 0:
                    continue
                try:
                    _ingest(profile, folder.name, path.name, data[: end + 1])
                except (OSError, ValueError, TypeError):
                    continue
                state[key] = {"offset": offset + end + 1, "seen": now}
                scanned += 1
    for key in list(state):
        if key not in seen:
            state.pop(key, None)
            dropped += 1
    if scanned or dropped:
        atomic_json(state_path, state)
    _prune(profile, now)
    return {"trae_harness_files": scanned} if scanned else {}


def _prune(profile, now):
    folder = _store_dir(profile)
    try:
        sessions = list(folder.iterdir())
    except OSError:
        return
    keep = []
    for session in sessions:
        if not session.is_dir() or session.is_symlink():
            continue
        for path in session.glob("*.json"):
            try:
                modified = path.stat().st_mtime
            except OSError:
                continue
            if now - modified > TURN_TTL:
                path.unlink(missing_ok=True)
            else:
                keep.append((modified, path))
    keep.sort(key=lambda item: item[0])
    for _, path in keep[:-MAX_TURNS]:
        path.unlink(missing_ok=True)


def load_turns(profile, session_id):
    if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
        return []
    folder = _store_dir(profile) / session_id
    try:
        paths = list(folder.glob("*.json"))
    except OSError:
        return []
    turns = []
    for path in paths:
        value = read_json(path)
        if isinstance(value, dict):
            turns.append(value)
    return sorted(turns, key=lambda item: (item.get("created_at_ms") or 0, str(item.get("turn_id") or "")))


def _norm(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()[:400]


def _convert(turn, mode):
    calls, results = [], []
    for item in turn.get("tool_calls") or []:
        if not isinstance(item, dict) or not item.get("id") or not item.get("name"):
            continue
        ident, name = str(item["id"]), str(item["name"])
        arguments = json.dumps(item.get("params") if item.get("params") is not None else {}, ensure_ascii=False)
        calls.append({"id": ident, "type": "function", "function": {
            "name": name, "arguments": clean(arguments, mode)}})
        raw = item.get("result")
        if raw is None:
            continue
        status = str(raw.get("status") or "").strip().lower() if isinstance(raw, dict) else ""
        error = str(raw.get("error_message") or "").strip() if isinstance(raw, dict) else ""
        results.append({
            "tool_call_id": ident, "tool_name": name,
            "content": clean(json.dumps(raw, ensure_ascii=False, default=str), mode),
            "has_error": bool(error) or (bool(status) and status not in {"success", "ok", "completed"}),
        })
    return calls, results


def merge_report_turns(profile, session_id, rows, *, tool_content="text"):
    """Fill tool calls/results missing from a Skill report using captured turns."""
    captured = load_turns(profile, session_id)
    if not captured or not rows:
        return 0
    used, matched = set(), {}
    pending = []
    for position, row in enumerate(rows):
        if not isinstance(row, dict) or row.get("tool_calls"):
            continue
        prompt = _norm(row.get("prompt_text"))
        candidates = []
        for index, turn in enumerate(captured):
            if index in used:
                continue
            prompts = [_norm(item) for item in turn.get("prompts") or [] if isinstance(item, str)]
            if prompt and (prompt in prompts or any(p and p[:200] == prompt[:200] for p in prompts)):
                candidates.append(index)
        if len(candidates) == 1:
            used.add(candidates[0])
            matched[position] = candidates[0]
        else:
            pending.append(position)
    remaining = [index for index in range(len(captured)) if index not in used]
    if pending and len(pending) == len(remaining):
        # Same number of turns on both sides: keep chronological order.
        for position, index in zip(pending, remaining):
            matched[position] = index
    elif pending:
        for position in pending:
            at = timestamp(rows[position].get("timestamp")) if rows[position].get("timestamp") else 0
            best, best_gap = None, None
            for index in remaining:
                if index in used:
                    continue
                created = float(captured[index].get("created_at_ms") or 0) / 1000.0
                gap = abs(created - at) if at and created else 0
                if best is None or gap < best_gap:
                    best, best_gap = index, gap
            if best is not None and (not at or best_gap <= _MATCH_WINDOW):
                used.add(best)
                matched[position] = best
    enriched = 0
    for position, index in matched.items():
        calls, results = _convert(captured[index], tool_content)
        if calls:
            rows[position]["tool_calls"] = calls
            rows[position]["tool_results"] = results
            enriched += 1
    return enriched
