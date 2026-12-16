"""Read-only projections of Case inputs and the original visible dialogue."""
from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import re

from teamEvolver.managed_agents.events import root_thread_id

_SNAPSHOT_PATH = "'{provenance,session_snapshot}'"
_MAX_PREVIEW_TURNS = 30
_MAX_PAGE_CHARS = 96 * 1024
_MAX_LEGACY_EVENTS_BYTES = 128 * 1024 * 1024
MAX_MATERIAL_BYTES = 20 * 1024 * 1024
_INLINE_TYPES = {
    "image/jpeg", "image/png", "image/gif", "image/webp", "image/avif", "image/bmp",
    "video/mp4", "video/webm", "video/quicktime", "video/ogg",
    "audio/mpeg", "audio/mp4", "audio/ogg", "audio/wav", "audio/x-wav", "audio/webm",
}


def material_content_type(material, raw=None):
    declared = material.get("media_type")
    if isinstance(declared, str) and (mime := declared.split(";", 1)[0].strip().lower()) in _INLINE_TYPES:
        return mime
    path = material.get("path")
    mime = mimetypes.guess_type(path)[0] if isinstance(path, str) else None
    if mime in _INLINE_TYPES:
        return mime
    if raw is not None and material.get("input_type") == "image":
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if raw.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if raw.startswith((b"GIF87a", b"GIF89a")):
            return "image/gif"
        if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
            return "image/webp"
    if raw is not None and material.get("input_type") == "video":
        if raw[4:8] == b"ftyp":
            return "video/mp4"
        if raw.startswith(b"\x1a\x45\xdf\xa3"):
            return "video/webm"
    return "application/octet-stream"


def _attachment(material, index, *, available=True):
    mime = material_content_type(material)
    path, turn, size, digest = (material.get(k) for k in ("path", "source_turn", "size", "sha256"))
    kind = mime.split("/")[0] if mime in _INLINE_TYPES else material.get("input_type")
    return {
        "index": index, "name": path.rsplit("/", 1)[-1] if isinstance(path, str) and path else None,
        "kind": kind if kind in ("image", "video", "audio") else "file",
        "available": available,
        **({"source_turn": turn} if type(turn) is int and turn > 0 else {}),
        **({"size": size} if type(size) is int and size >= 0 else {}),
        **({"sha256": digest} if isinstance(digest, str) and len(digest) == 64 else {}),
    }


def case_summary(value):
    materials = value.get("materials", [])
    return {k: v for k, v in value.items() if k != "materials"} | {
        "attachments": [_attachment(row, i) for i, row in enumerate(materials)],
    }


def case_view_sql(case, view, *, index_parameter=None):
    # `case` and `index_parameter` are internal SQL fragments, never HTTP parameters.
    snapshot = f"({case} #> {_SNAPSHOT_PATH})"
    if view == "snapshot":
        return snapshot
    if view == "material":
        return f"({case}->'materials'->{index_parameter}::int)"
    if view != "summary":
        raise ValueError("Unsupported Case view")
    return f"""
        jsonb_build_object(
            'case_id', {case}->'case_id', 'query', {case}->'query',
            'skill_ids', {case}->'skill_ids', 'checks', {case}->'checks',
            'provenance', jsonb_strip_nulls(jsonb_build_object(
                'session_id', {case}#>'{{provenance,session_id}}', 'trace_id', {case}#>'{{provenance,trace_id}}'
            )),
            'metadata', jsonb_strip_nulls(jsonb_build_object('title', {case}#>'{{metadata,title}}')),
            'has_session_snapshot', COALESCE(
                jsonb_typeof({snapshot}) = 'object' AND {snapshot} <> '{{}}'::jsonb, false),
            'materials', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
                'path', m->'path', 'size', m->'size', 'sha256', m->'sha256',
                'source_turn', m->'source_turn', 'media_type', m->'media_type', 'input_type', m->'input_type'
            ) ORDER BY ord), '[]'::jsonb)
            FROM jsonb_array_elements(CASE WHEN jsonb_typeof({case}->'materials')='array'
                    THEN {case}->'materials' ELSE '[]'::jsonb END) WITH ORDINALITY AS item(m, ord))
        )
    """


def original_material(snapshot, index):
    materials = snapshot.get("source_materials")
    if not isinstance(materials, list) or not 0 <= index < len(materials):
        return None
    material = materials[index]
    return material if isinstance(material, dict) and _archived(material) else None


def _archived(material):
    size, digest = material.get("size"), material.get("sha256")
    return (type(size) is int and 0 < size <= MAX_MATERIAL_BYTES and isinstance(digest, str)
            and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)
            and (bool(material.get("content_b64")) or material.get("object_ref") == f"ma/materials/{digest}"))


def verified_material_bytes(material, raw=None):
    digest, size = material.get("sha256"), material.get("size")
    if type(size) is not int or not 0 < size <= MAX_MATERIAL_BYTES:
        raise ValueError("Invalid Replay material size")
    if raw is None:
        encoded = material.get("content_b64")
        if not isinstance(encoded, str) or len(encoded) != ((size + 2) // 3) * 4:
            raise ValueError("Invalid Replay material encoding")
        raw = base64.b64decode(encoded, validate=True)
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Replay material hash or size mismatch")
    return raw


def archived_material(raw, index):
    snapshot = json.loads(raw)
    return original_material(snapshot, index) if isinstance(snapshot, dict) else None


def _list(value):
    return value if isinstance(value, list) else []


def _original_attachments(snapshot, turns):
    attachments, file_ids, urls, encoded = [], set(), set(), set()
    for index, row in enumerate(_list(snapshot.get("source_materials"))):
        if not isinstance(row, dict):
            continue
        attachments.append(_attachment(row, index, available=_archived(row)))
        for values, field in ((file_ids, "original_file_id"), (urls, "source_url_hash"), (encoded, "content_b64")):
            if isinstance(value := row.get(field), str) and value:
                values.add(value)
    for number, turn in turns:
        for block in _list(turn.get("attachments")):
            if not isinstance(block, dict) or not isinstance(source := block.get("source"), dict):
                continue
            file_id, data, url = (source.get(k) for k in ("file_id", "data", "url"))
            url_hash = hashlib.sha256(url.encode()).hexdigest() if isinstance(url, str) else None
            if ((isinstance(file_id, str) and file_id in file_ids) or url_hash in urls
                    or (isinstance(data, str) and data in encoded)):
                continue
            name = source.get("filename") or source.get("mount_path")
            item = _attachment({"path": name, "source_turn": number, "media_type": source.get("media_type")},
                               None, available=False)
            if item["kind"] == "file" and block.get("type") in ("image", "video", "audio"):
                item["kind"] = block["type"]
            attachments.append(item)
    return attachments


def _conversation_turns(snapshot):
    return [(i, t) for i, t in enumerate(_list(snapshot.get("turns")), 1) if isinstance(t, dict)
            and (t.get("prompt_role") or t.get("prompt_origin")) not in ("system", "developer", "tool", "assistant")
            and not t.get("is_auto_continuation")]


def _text(value):
    return value if isinstance(value, str) and value.strip() else ""


def _assistant_messages(turn):
    for message in _list(turn.get("messages")):
        if (not isinstance(message, dict) or message.get("role") != "assistant"
                or "ma_event" in message or message.get("tool_calls") or message.get("function_call")
                or message.get("visibility") in ("internal", "hidden", "private")):
            continue
        value = message.get("content")
        reply = _text(value) or "\n".join(
            text for block in _list(value) if isinstance(block, dict) and block.get("type") in ("text", "output_text")
            and (text := _text(block.get("text")))
        )
        if reply:
            yield message.get("session_thread_id"), reply


def transcript_source(raw):
    """Identify the one optional archive lookup for old MA thread projections."""
    snapshot = json.loads(raw)
    if not isinstance(snapshot, dict):
        raise ValueError("Session snapshot must be an object")
    runtime = snapshot.get("runtime")
    if not isinstance(runtime, dict) or runtime.get("type") != "managed-agents":
        return snapshot, "", None
    context, meta = snapshot.get("runtime_context"), snapshot.get("meta")
    root = _text(context.get("root_thread_id")) if isinstance(context, dict) else ""
    ref = meta.get("raw_events") if isinstance(meta, dict) else None
    if root or not isinstance(ref, dict):
        return snapshot, root, None
    digest, size = ref.get("sha256"), ref.get("size")
    if (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or ref.get("object_ref") != f"ma/events/{digest}"
            or type(size) is not int or not 0 < size <= _MAX_LEGACY_EVENTS_BYTES):
        return snapshot, "", None
    if any(not _text(turn.get("response_text")) and any(thread for thread, _ in _assistant_messages(turn))
           for _, turn in _conversation_turns(snapshot)):
        return snapshot, "", ref
    return snapshot, "", None


def archived_root_thread(raw, ref):
    if len(raw) != ref["size"] or hashlib.sha256(raw).hexdigest() != ref["sha256"]:
        return ""
    try:
        events = json.loads(raw)
    except ValueError:
        return ""
    return root_thread_id(events) if isinstance(events, list) else ""


def transcript_preview(snapshot, cursor=None, *, root_thread=""):
    """Page visible prompt/reply text, splitting an oversized turn without losing text."""
    turns = _conversation_turns(snapshot)
    row_index, offset = map(int, cursor.split(":")) if cursor else (0, 0)
    result, budget = [], _MAX_PAGE_CHARS
    while row_index < len(turns) and len(result) < _MAX_PREVIEW_TURNS and budget > 0:
        number, turn = turns[row_index]
        prompt = _text(turn.get("prompt_text")).split("<user-prompt-submit-hook>", 1)[0]
        reply = _text(turn.get("response_text")) or "\n".join(
            text for thread, text in _assistant_messages(turn) if thread in (None, "", root_thread)
        )
        if offset and offset >= len(prompt) + len(reply):
            raise ValueError("Invalid transcript cursor")
        prompt_part = prompt[offset:offset + budget]
        reply_offset = max(0, offset - len(prompt))
        reply_part = reply[reply_offset:reply_offset + budget - len(prompt_part)]
        result.append({"turn": number, "prompt_text": prompt_part, "response_text": reply_part})
        count = len(prompt_part) + len(reply_part)
        budget -= count
        if offset + count < len(prompt) + len(reply):
            offset += count
        else:
            row_index, offset = row_index + 1, 0
    next_cursor = f"{row_index}:{offset}" if row_index < len(turns) else None
    return {"turns": result, "turn_count": len(turns), "truncated": next_cursor is not None, "next_cursor": next_cursor,
            **({"original_attachments": _original_attachments(snapshot, turns)} if not cursor else {})}
