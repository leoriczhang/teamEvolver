"""Read structured records from newer local Agent runtimes."""

import json
from pathlib import Path

from . import transcripts as tx


def _text(content):
    return tx.text_blocks(content) or (content if isinstance(content, str) else "")


def _object_list(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _complete(turn):
    return turn and turn.response and turn.completed and set(turn.calls) <= set(turn.results)


def pi(rows, ident):
    header = tx.obj(rows[0]) if rows else {}
    if header.get("type") != "session" or header.get("id") != ident or header.get("parentSession"):
        return []
    # Only accept the active branch supplied by the extension, not the whole session tree.
    if header.get("te_active_branch") is not True:
        return []
    turns, turn = [], None
    prev = None
    for row in rows[1:]:
        if not row.get("id") or row.get("parentId") != prev:
            return []
        prev = row["id"]
        if row.get("type") == "compaction":
            continue
        if row.get("type") != "message":
            continue
        msg = tx.obj(row.get("message"))
        role, content = msg.get("role"), msg.get("content")
        at = tx.timestamp(msg.get("timestamp") or row.get("timestamp"))
        if role == "user":
            if _complete(turn):
                turns.append(turn)
            turn = tx.Turn(row["id"], at, header.get("cwd", ""), [_text(content)])
        elif turn and role == "assistant":
            why = msg.get("stopReason")
            turn.response, turn.completed = "", 0
            if why in {"aborted", "error"}:
                continue
            turn.observe_model(msg.get("model"))
            for block in _object_list(content):
                if block.get("type") == "toolCall":
                    turn.call(block.get("id"), block.get("name"), block.get("arguments"))
            if why == "stop":
                turn.response, turn.completed = _text(content), at
        elif turn and role == "toolResult":
            turn.result(msg.get("toolCallId"), _text(content), msg.get("isError"))
    return [*turns, turn] if _complete(turn) else turns


def opencode(rows, ident):
    header = rows[0] if rows else {}
    if header.get("id") != ident or header.get("parentID") or header.get("type") != "te_opencode_session":
        return []
    # Work backwards from the session's current directory to recover the original one.
    cwd = header.get("cwd", "")
    for row in reversed(rows[1:]):
        if row.get("type") == "location-switched":
            previous = tx.obj(tx.obj(row.get("previous")).get("location"))
            if tx.obj(row.get("location")).get("directory") != cwd or not previous.get("directory"):
                return []
            cwd = previous["directory"]
    turns, turn = [], None
    for row in rows[1:]:
        kind, key = row.get("type"), row.get("id")
        at = tx.timestamp(tx.obj(row.get("time")).get("created"))
        if kind == "location-switched":
            cwd = tx.obj(row.get("location")).get("directory")
            if turn and isinstance(cwd, str):
                turn.paths.add(cwd)
        elif kind == "user":
            turn = tx.Turn(key, at, cwd, [_text(row.get("text"))]) if isinstance(key, str) else None
        elif turn and kind == "assistant":
            if not row.get("error"):
                turn.observe_model(row.get("modelID"))
            content = _object_list(row.get("content"))
            turn.response = _text(content) if not row.get("error") and row.get("finish") == "stop" else ""
            for part in content:
                if part.get("type") != "tool":
                    continue
                state = tx.obj(part.get("state"))
                call_id = part.get("id")
                turn.call(call_id, part.get("name"), state.get("input"))
                if state.get("status") == "streaming":
                    continue
                if state.get("status") == "completed":
                    turn.result(call_id, _text(state.get("content")))
                elif state.get("status") == "error":
                    turn.result(call_id, _text(state.get("content")) or state.get("error"), True)
        elif turn and kind == "idle":
            turn.completed = at
            if row.get("outcome") == "succeeded" and _complete(turn):
                turns.append(turn)
            turn = None
    return turns


def opencode_export(doc, ident, cwd, observed):
    """Project only the public fields used by the adapter, dropping reasoning and provider metadata."""
    header = tx.obj(doc.get("info"))
    directory = tx.obj(header.get("location")).get("directory")
    if (header.get("id") != ident or header.get("parentID") or header.get("fork")
            or not isinstance(directory, str) or Path(directory).resolve() != Path(cwd).resolve()
            or header.get("outcome") != "succeeded"):
        return []
    rows = [{"type": "te_opencode_session", "id": ident, "cwd": directory}]
    for msg in _object_list(doc.get("messages")):
        kind = msg.get("type")
        if kind not in {"user", "assistant", "idle", "location-switched"}:
            continue
        row = {k: msg[k] for k in ("id", "type", "time", "finish", "text", "outcome", "location", "previous")
               if k in msg}
        if kind == "assistant":
            if isinstance(msg.get("modelID"), str):
                row["modelID"] = msg["modelID"]
            row["error"] = bool(msg.get("error"))
            row["content"] = []
            for part in _object_list(msg.get("content")):
                if part.get("type") == "text":
                    row["content"].append({"type": "text", "text": part.get("text")})
                if part.get("type") == "tool":
                    state = tx.obj(part.get("state"))
                    row["content"].append({
                        "type": "tool", "id": part.get("id"), "name": part.get("name"),
                        "state": {**{k: state[k] for k in ("status", "input", "error") if k in state},
                                  "content": _text(state.get("content"))},
                    })
        rows.append(row)
    latest = rows[-1]
    if latest["type"] != "idle" or tx.timestamp(tx.obj(latest.get("time")).get("created")) < observed:
        return []
    return rows


def hermes(rows, ident):
    if len(rows) != 2:
        return []
    header, export = rows
    if header.get("type") != "te_hermes_session" or header.get("id") != ident:
        return []
    session = tx.obj(export.get("session")) or export
    if ((session.get("id") or session.get("session_id")) != ident or session.get("parent_session_id")
            or session.get("source") not in (None, "cli")):
        return []
    turns, turn = [], None
    for msg in _object_list(export.get("messages")):
        if msg.get("archived") or msg.get("is_archived"):
            continue
        at = tx.timestamp(msg.get("timestamp"))
        role, content = msg.get("role"), msg.get("content")
        if role == "user":
            if _complete(turn):
                turns.append(turn)
            key = msg.get("id")
            turn = tx.Turn(str(key), at, header.get("cwd", ""), [_text(content)]) if key is not None else None
        elif turn and role == "assistant":
            calls = _object_list(msg.get("tool_calls"))
            turn.observe_model(msg.get("model"))
            turn.response, turn.completed = "", 0
            for call in calls:
                fn = tx.obj(call.get("function"))
                turn.call(call.get("id"), fn.get("name"), fn.get("arguments"))
            if not calls and msg.get("finish_reason") not in {"error", "length", "tool_calls"}:
                turn.response, turn.completed = _text(content), at
        elif turn and role == "tool":
            failed = bool(msg.get("is_error"))
            if isinstance(content, str):
                try:
                    failed |= bool(tx.obj(json.loads(content)).get("error"))
                except ValueError:
                    pass
            turn.result(msg.get("tool_call_id"), content, failed)
    return [*turns, turn] if _complete(turn) else turns


def hermes_projection(export):
    source = tx.obj(export.get("session")) or export
    session = {k: source[k] for k in ("id", "session_id", "source", "parent_session_id") if k in source}
    keys = ("id", "role", "timestamp", "tool_calls", "tool_call_id", "is_error",
            "archived", "is_archived", "finish_reason", "model")
    messages = [{**{k: row[k] for k in keys if k in row}, "content": _text(row.get("content"))}
                for row in _object_list(export.get("messages")) if row.get("role") in {"user", "assistant", "tool"}]
    return {"session": session, "messages": messages}


def cursor(rows, ident):
    # Cursor writes one file per conversation. Never infer turn time from file mtime.
    turns, turn = [], None
    for row in rows:
        msg = tx.obj(row.get("message"))
        role = row.get("role") or msg.get("role")
        content = msg.get("content")
        at = tx.timestamp(row.get("timestamp") or msg.get("timestamp"))
        if row.get("conversation_id") not in (None, ident):
            return []
        if role == "user" and _text(content) and not any(
                b.get("type") == "tool_result" for b in _object_list(content)):
            key = row.get("id") or msg.get("id")
            turn = tx.Turn(key, at, row.get("cwd", ""), [_text(content)]) if isinstance(key, str) else None
        elif turn and role == "assistant":
            for block in _object_list(content):
                if block.get("type") == "tool_use":
                    turn.call(block.get("id"), block.get("name"), block.get("input"))
            turn.observe_model(msg.get("model"))
            turn.response = _text(content)
        elif turn and row.get("type") == "turn_ended":
            turn.completed = at
            if row.get("status") == "success" and _complete(turn):
                turns.append(turn)
            turn = None
        elif turn:
            for block in _object_list(content):
                if block.get("type") == "tool_result":
                    turn.result(block.get("tool_use_id"), _text(block.get("content")), block.get("is_error"))
    return turns


def parse(path, rows, runtime, ident):
    if runtime == "kimi-code":
        from . import kimi_session

        return kimi_session.parse(path, rows, ident)
    if runtime == "qoder":
        return tx.claude(rows, ident)
    if runtime == "cursor" and ident not in {Path(path).stem, Path(path).parent.name}:
        return []
    return {"pi-agent": pi, "opencode": opencode, "hermes-agent": hermes, "cursor": cursor}[runtime](rows, ident)
