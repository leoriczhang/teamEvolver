"""Read exact image attachments from an explicitly allowed Feishu chat."""

import asyncio
import base64
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from teamEvolver.managed_agents import MAClient

from .repository import MARepository

_IMAGE = re.compile(r"!\[image\]\((img_v3_[A-Za-z0-9_-]+)\)")
_LIMIT = 20 * 1024 * 1024


async def _cli(binary, *args):
    proc = await asyncio.create_subprocess_exec(
        binary, "im", *args, "--as", "user",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        raw, _ = await asyncio.wait_for(proc.communicate(), 25)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise
    if proc.returncode or len(raw) > 4 * 1024 * 1024:
        return {}
    value = json.loads(raw)
    data = value.get("data") if isinstance(value, dict) and value.get("ok") is True else None
    return data if isinstance(data, dict) else {}


async def recover_images(services, tenant, session, *, cli=_cli):
    """Use only a provisioned tenant/connection/chat and IDs from its MA archive."""
    try:
        rules = json.loads(os.environ.get("TEAMEVOLVER_FEISHU_IMAGE_SOURCES", "{}"))
    except ValueError:
        return []
    runtime = session.get("runtime") or {}
    connection = runtime.get("connection_id")
    tenant_rules = rules.get(tenant) if isinstance(rules, dict) else None
    rule = tenant_rules.get(connection) if isinstance(tenant_rules, dict) else None
    binary = os.environ.get("TEAMEVOLVER_LARK_CLI", "")
    if (runtime.get("type") != "managed-agents" or not isinstance(rule, list)
            or not rule or len(rule) > 10 or not all(
                isinstance(chat, str) and re.fullmatch(r"oc_[a-z0-9]+", chat) for chat in rule
            ) or not Path(binary).is_absolute()):
        return []
    turns = session.get("turns") or []
    if not turns:
        return []
    keys = set(_IMAGE.findall(turns[0].get("prompt_text") or ""))
    if not keys or len(keys) > 10:
        return []
    resources = (session.get("runtime_context") or {}).get("resources") or []
    file_ids = {r.get("file_id") for r in resources if isinstance(r, dict) and r.get("type") == "file"}
    requested = {r.get("file_id") for r in runtime.get("materials_missing") or []
                 if isinstance(r, dict) and r.get("file_id")}
    if (not requested or not requested <= file_ids or len(requested) > len(keys)
            or any(not isinstance(fid, str) or not re.fullmatch(r"file-[A-Za-z0-9-]+", fid)
                   for fid in requested)):
        return []
    async with services.tx.tenant_tx(tenant) as conn:
        row = await MARepository(services.tx).connection(conn, connection)
        if not row or not row["enabled"]:
            return []
        config = row["config"]
        secret = await services.extras["secret_repo"].resolve(conn, secret_ref=config["ma_secret_ref"])
    if not secret:
        return []
    async with MAClient(config["ma_base_url"], secret, timeout=12) as client:
        records = await asyncio.gather(*(client.request("GET", f"files/{fid}") for fid in sorted(requested)))
    selected = []
    for record in records:
        name, size = str(record.get("filename") or ""), record.get("bytes")
        found = {key for key in keys if name in {key + ".jpg", key + ".jpeg"}}
        if (len(found) != 1 or record.get("id") not in requested or record.get("status") != "active"
                or type(size) is not int or not 0 < size <= _LIMIT
                or record.get("mime_type") != "image/jpeg" or type(record.get("created_at")) is not int):
            return []
        selected.append((record, found.pop()))
    if ({record["id"] for record, _ in selected} != requested
            or len({key for _, key in selected}) != len(selected)
            or sum(record["bytes"] for record, _ in selected) > 64 * 1024 * 1024):
        return []
    created = [datetime.fromtimestamp(record["created_at"], timezone.utc) for record, _ in selected]
    if max(created) - min(created) > timedelta(minutes=10):
        return []
    page = await cli(
        binary, "+messages-search", "--chat-id", ",".join(rule), "--include-attachment-type", "image",
        "--start", (min(created) - timedelta(minutes=5)).isoformat(),
        "--end", (max(created) + timedelta(minutes=2)).isoformat(), "--page-limit", "3", "--no-reactions",
    )
    if page.get("has_more"):
        return []
    result = []
    with tempfile.TemporaryDirectory(prefix="te-feishu-input-") as temp:
        for record, key in selected:
            # Cards can repeat the resource; prefer the original media/post, and reject ambiguous originals.
            matches = [m for m in page.get("messages") or [] if m.get("chat_id") in rule
                       and m.get("msg_type") in {"image", "post"}
                       and re.fullmatch(r"om_[a-z0-9]+", str(m.get("message_id") or ""))
                       and key in re.findall(r"img_v3_[A-Za-z0-9_-]+", json.dumps(m.get("content")))]
            if len(matches) != 1:
                return []
            message_id = matches[0]["message_id"]
            path = Path(temp) / record["filename"]
            await cli(binary, "+messages-resources-download", "--message-id", message_id,
                      "--file-key", key, "--type", "image", "--output", str(path))
            if not path.is_file() or path.stat().st_size != record["bytes"]:
                return []
            raw = path.read_bytes()
            if not (raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9")):
                return []
            result.append({
                "path": "uploads/" + record["filename"], "original_file_id": record["id"],
                "media_type": "image/jpeg", "input_type": "image", "source_turn": 1,
                "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                "content_b64": base64.b64encode(raw).decode("ascii"),
                "feishu_message_id": message_id, "feishu_image_key": key,
            })
    return result
