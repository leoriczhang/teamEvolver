"""Recover the exact Feishu text read by the original MA Session."""

import base64
import hashlib
import re
from urllib.parse import urlsplit


def document_key(url):
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    host = parsed.hostname or ""
    parts = parsed.path.strip("/").split("/")
    if (parsed.scheme not in {"http", "https"} or parsed.username or len(parts) != 2
            or not any(host == domain or host.endswith("." + domain) for domain in
                       ("feishu.cn", "larkoffice.com", "larksuite.com", "feishu.doubao.com"))
            or parts[0] not in {"wiki", "docx", "doc", "sheets", "base"}
            or not re.fullmatch(r"[A-Za-z0-9_-]+", parts[1])):
        return None
    return (*parts, parsed.fragment)


def archived_document_materials(events, user_urls):
    """Join authorization and read receipts by exact call ID and sandbox path."""
    wanted = {document_key(url) for url in user_urls} - {None}
    calls, paths, candidates = {}, {}, {}
    for event in events:
        if not isinstance(event, dict):
            continue
        kind, ident = event.get("type"), event.get("id")
        if kind in {"agent.custom_tool_use", "agent.tool_use"} and ident:
            calls[ident] = event
        if kind not in {"user.custom_tool_result", "agent.tool_result"} or (
                event.get("is_error") or event.get("has_error")):
            continue
        call = calls.get(event.get("custom_tool_use_id") or event.get("tool_use_id")) or {}
        args = call.get("input") or call.get("arguments") or {}
        if not isinstance(args, dict):
            continue
        blocks = event.get("content") or []
        if not isinstance(blocks, list) or not all(isinstance(b, dict) and isinstance(b.get("text"), str)
                                                    for b in blocks):
            continue
        text = "".join(b["text"] for b in blocks)
        if kind == "user.custom_tool_result" and call.get("name") == "authorize_feishu_doc":
            key = document_key(args["url"]) if isinstance(args.get("url"), str) else None
            receipt = re.fullmatch(
                r"正文已保存到生产沙箱[：:]\s*(/mnt/session/storage/feishu-documents/[A-Za-z0-9_.-]+\.txt)\s*",
                text,
            )
            if key in wanted and receipt:
                paths[receipt[1]] = (key, ident)
        elif kind == "agent.tool_result" and call.get("name") == "read" and set(args) == {"file_path"}:
            path = args["file_path"]
            if not isinstance(path, str) or path not in paths:
                continue
            lines = [line.split("\t", 1) for line in text.splitlines()]
            if not lines or len(lines) >= 2000 or any(len(parts) != 2 or parts[0].strip() != str(i)
                                                     for i, parts in enumerate(lines, 1)):
                continue
            raw = ("\n".join(parts[1] for parts in lines) + "\n").encode()
            if not raw.strip() or len(raw) > 2 * 1024 * 1024:
                continue
            digest = hashlib.sha256(raw).hexdigest()
            key, receipt_id = paths[path]
            candidates.setdefault(key, {})[digest] = {
                "path": "uploads/feishu/" + path.rsplit("/", 1)[-1],
                "sha256": digest, "size": len(raw), "content_b64": base64.b64encode(raw).decode(),
                "media_type": "text/plain", "input_type": "document", "source_document": list(key),
                "read_event_id": ident, "authorization_event_id": receipt_id,
            }
    return [next(iter(versions.values())) for key, versions in sorted(candidates.items())
            if len(versions) == 1]
