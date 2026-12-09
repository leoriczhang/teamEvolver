"""Project only successful, attributable MA usage receipts from stored events."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shlex
from collections import defaultdict
from datetime import datetime

from ..managed_agents.events import TOOL_USES, complete, text
from ..storage.postgres import PostgresObjectStore

REVISION = 1
_RESULTS = {"agent.tool_result", "agent.mcp_tool_result", "agent.custom_tool_result"}
_PATH = re.compile(r"^/mnt/skills/([^/]+)/(SKILL\.md|references/experience/(?:[^/]+/)*[^/]+\.md)$")
_READS = {"read", "read_file", "readfile", "view_file"}


def _input(event):
    value = event.get("input") or event.get("arguments")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _path(tool, args):
    if tool in _READS:
        return next((args[key] for key in ("file_path", "path", "filePath")
                     if isinstance(args.get(key), str)), "")
    if tool not in {"bash", "shell"}:
        return ""
    command = args.get("command")
    if not isinstance(command, str) or any(c in command for c in "\n\r;&|<>`$*?"):
        return ""
    try:
        command = shlex.split(command)
    except ValueError:
        return ""
    if len(command) == 2 and command[0] == "cat":
        return command[1]
    if len(command) == 4 and command[0:2] == ["sed", "-n"] and re.fullmatch(r"\d+(,\d+)?p", command[2]):
        return command[3]
    return ""


def _identity_map(versions):
    identities = defaultdict(set)
    for item in versions or []:
        if not isinstance(item, dict):
            continue
        name, ident = item.get("name"), item.get("skill_id") or item.get("name")
        if not isinstance(name, str) or not name or not isinstance(ident, str) or not ident:
            continue
        version = item.get("version")
        version = int(version) if str(version).isdigit() and len(str(version)) <= 9 else None
        for key in {name, ident}:
            identities[key].add((ident, name, version))
    return identities


def usage_receipts(events, versions):
    """Return normalized occurrences; ignore previews, failures and ambiguous paths."""
    identities = _identity_map(versions)
    events = complete([event for event in events if isinstance(event, dict) and isinstance(event.get("id"), str)])
    calls = {event["id"]: event for event in events if event.get("type") in TOOL_USES}
    seen, output = set(), []
    for event in events:
        if event.get("type") not in _RESULTS:
            continue
        call_id = event.get("tool_use_id") or event.get("mcp_tool_use_id") or event.get("custom_tool_use_id")
        if not isinstance(call_id, str):
            continue
        call = calls.get(call_id)
        if not call or call_id in seen or event.get("is_error") is True or event.get("has_error") is True:
            continue
        if event.get("exit_code") not in (None, 0, "0") or event.get("status") in ("error", "failed"):
            continue
        tool = str(call.get("name") or "").lower()
        args = _input(call)
        explicit = tool in {"skill", "skill_view"}
        path = _PATH.fullmatch(_path(tool, args)) if not explicit else None
        if explicit:
            key, entry = args.get("name") or args.get("skill_name") or args.get("skill_id"), "SKILL.md"
        elif path and not {".", ".."} & set(path[0].split("/")):
            key, entry = path.groups()
        else:
            continue
        if not isinstance(key, str) or "." in entry.split("/") or ".." in entry.split("/"):
            continue
        known = identities.get(key, set())
        if not known or len({row[0] for row in known}) != 1:
            continue
        ident, name, version = sorted(known, key=lambda v: (v[1], v[2] or 0))[0]
        if len({row[2] for row in known}) != 1:
            version = None
        # Generic reads must return actual content. Bounded shell reads only
        # count if the returned payload includes Markdown, not a shell status.
        body = text(event).strip()
        if not body or (tool in {"bash", "shell"} and not re.search(r"(?m)^(?:#{1,6} |---\s*$)", body)):
            continue
        if re.match(r"(?i)^(?:error|failed|permission denied|file not found|(?:cat|sed):)\b", body):
            continue
        try:
            at = datetime.fromisoformat(str(event.get("processed_at") or ""))
        except ValueError:
            continue
        if at.tzinfo is None:
            continue
        # With no native invocation boundary, don't reinterpret generic reads
        # of SKILL.md as repeated invocations.
        if entry == "SKILL.md" and not explicit:
            continue
        kind = "skill" if entry == "SKILL.md" else "experience"
        asset = ident if kind == "skill" else f"{ident}:{entry}"
        label = name if kind == "skill" else entry.rsplit("/", 1)[-1][:-3]
        seen.add(call_id)
        output.append((call_id, event["id"], kind, asset, name, label, version, at))
    return output


async def index_archives(services, *, tenant_id: str):
    """Bounded local backfill on the existing tenant Worker dispatch pass."""
    tx, schema = services.tx, services.tx.pool.schema
    store = PostgresObjectStore(tx, tenant_id)
    async with tx.tenant_tx(tenant_id) as conn:
        locked = await conn.fetchval(
            "SELECT pg_try_advisory_xact_lock(hashtextextended($1,0))", f"{tenant_id}:workbench-usage")
        if not locked:
            return
        rows = await conn.fetch(f"""
            SELECT s.session_id, s.content_hash, s.meta->'raw_events' AS raw,
                   coalesce(s.meta->'available_skill_versions','[]') ||
                   coalesce(s.meta->'used_skill_versions','[]') AS versions,
                   s.meta->>'ma_connection_id' AS connection_id,
                   s.meta->>'ma_parent_session_id' AS source_id
            FROM {schema}.sessions s
            LEFT JOIN {schema}.workbench_usage_projection i ON i.archive_id=s.session_id
            WHERE s.tenant_id=$1 AND s.meta ? 'raw_events'
              AND nullif(s.meta->>'ma_parent_session_id','') IS NOT NULL
              AND nullif(s.meta->>'ma_connection_id','') IS NOT NULL
              AND (i.content_hash IS DISTINCT FROM s.content_hash OR i.revision IS DISTINCT FROM $2)
            ORDER BY s.ingested_at DESC, s.session_id LIMIT 12
        """, tenant_id, REVISION)
        for row in rows:
            raw = row["raw"] if isinstance(row["raw"], dict) else json.loads(row["raw"] or "{}")
            raw = raw if isinstance(raw, dict) else {}
            ref, digest = raw.get("object_ref"), raw.get("sha256")
            data = None
            if digest and ref == f"ma/events/{digest}":
                try:
                    data = await store.get(conn, ref)
                except (FileNotFoundError, ValueError):
                    pass
            versions = row["versions"] if isinstance(row["versions"], list) else json.loads(row["versions"] or "[]")
            receipts = await asyncio.to_thread(_verified_receipts, data, digest, versions)
            source_key = f"{row['connection_id']}:{row['source_id']}"
            if receipts:
                await conn.executemany(f"""
                    INSERT INTO {schema}.workbench_usage_events
                    (tenant_id,connection_id,source_key,source_session_id,event_id,receipt_id,kind,
                     asset_key,skill_name,label,version,occurred_at)
                    VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)
                    ON CONFLICT (tenant_id,source_key,event_id,kind,asset_key) DO NOTHING
                """, [(tenant_id, row["connection_id"], source_key, row["source_id"], *r) for r in receipts])
            await conn.execute(f"""
                INSERT INTO {schema}.workbench_usage_projection
                    (tenant_id,archive_id,content_hash,revision,source_key,available)
                VALUES ($1,$2,$3,$4,$5,$6)
                ON CONFLICT (tenant_id,archive_id) DO UPDATE SET
                    content_hash=EXCLUDED.content_hash,revision=EXCLUDED.revision,
                    source_key=EXCLUDED.source_key,available=EXCLUDED.available,indexed_at=clock_timestamp()
            """, tenant_id, row["session_id"], row["content_hash"], REVISION, source_key, receipts is not None)


def _verified_receipts(data, digest, versions):
    if data is None or hashlib.sha256(data).hexdigest() != digest:
        return None
    try:
        events = json.loads(data)
    except (ValueError, UnicodeError):
        return None
    return usage_receipts(events, versions) if isinstance(events, list) else None
