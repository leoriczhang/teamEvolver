"""Resumable complete MA Session ranges into mandatory ingestion."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import mimetypes
import time
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from urllib.parse import urlsplit

import httpx

from session_ingestion.submission import SUBMISSION_REVISION, apply_submission, submission_metadata
from teamEvolver.managed_agents import MAError
from teamEvolver.managed_agents.events import (
    child_threads,
    complete,
    metrics,
    root_thread_id,
    stable_end,
    tag_values,
    turns,
)
from teamEvolver.runtime import TaskAttemptStopped
from teamEvolver.storage.postgres import PostgresObjectStore

from .commands import connection_resource, enqueue
from .discovery import agent_graph
from .repository import MARepository
from .schemas import canonical, digest

PROJECTION_REVISION = "ma-session-inputs-v5"
COLLECTION_SLICE_SECONDS = 15


async def save_object(services, tenant_id, category, data):
    sha = hashlib.sha256(data).hexdigest()
    key = f"ma/{category}/{sha}"
    async with services.tx.tenant_tx(tenant_id) as conn:
        await PostgresObjectStore(services.tx, tenant_id).put(conn, key, data)
    return {"object_ref": key, "sha256": sha, "size": len(data)}


async def session_events(client, session_id):
    main = complete(await client.history(session_id))
    threads = await client.listing(f"sessions/{session_id}/threads", max_pages=10)
    child_events, children_done = [], True
    for thread in child_threads(main, threads):
        # Main timeline may also contain child messages: complete() deduplicates.
        history = complete(await client.history(session_id, thread["id"]))
        child_events.extend({**event, "session_thread_id": thread["id"]} for event in history)
        if thread.get("status") not in {"idle", "terminated", "failed", "completed"}:
            children_done = False
        elif thread.get("status") == "idle":
            end = history[-1] if history else {}
            if end.get("stop_reason", {}).get("type") == "requires_action":
                children_done = False
    # Merge by processed time, including stable ordering for equal timestamps.
    combined = complete(main + child_events)
    combined.sort(key=lambda event: str(event.get("processed_at") or "\uffff"))
    return main, combined, children_done


async def runtime_snapshot(client, session):
    ref = session.get("agent") or {}
    if not isinstance(ref, dict) or not ref.get("id") or ref.get("version") is None:
        return {"snapshot_missing": True, "snapshot_reason": "Session Agent version is unavailable"}
    overrides = {k: v for k, v in ref.items() if k not in
                 {"id", "type", "version", "overridden_fields", "base_agent", "scene", "created_at", "updated_at"}}
    fields = {str(field).split(".", 1)[0] for field in ref.get("overridden_fields") or []}
    if (fields & {"system", "skills", "multiagent"}) - overrides.keys() or (fields and not overrides):
        return {"snapshot_missing": True, "snapshot_reason": "Session overrides are unavailable"}
    graph = await agent_graph(client, ref["id"], ref["version"], overrides=overrides)
    environment = session.get("environment")
    # Environments are unversioned. Reading today's Environment cannot establish
    # what executed historically; fail closed if Session has no config snapshot.
    if not isinstance(environment, dict) or not isinstance(environment.get("config"), dict):
        return {"agent_graph": graph, "snapshot_missing": True,
                "snapshot_reason": "Session Environment config snapshot is unavailable"}
    # Native readback uses null for an explicitly empty Vault list. Absence of
    # the field still means we have no recorded credential-binding evidence.
    vault_ids = session.get("vault_ids")
    if "vault_ids" in session and vault_ids is None:
        vault_ids = []
    if not isinstance(vault_ids, list) or any(not isinstance(v, str) or not v for v in vault_ids):
        return {"agent_graph": graph, "environment": environment, "snapshot_missing": True,
                "snapshot_reason": "Session Vault references are unavailable"}
    return {"agent_graph": graph, "environment": environment, "vault_ids": list(vault_ids),
            "snapshot_missing": False}


async def materials(client, events, services, tenant_id, resources=()):
    output, missing, total, seen = [], [], 0, set()
    missing.extend({"resource_type": resource.get("type"), "reason": "input resource bytes are unavailable"}
                   for resource in resources if resource.get("type") != "file")
    inputs = list(enumerate((event for event in events if event.get("type") == "user.message"), 1))
    inputs.extend((None, {"type": "user.message", "content": [{"type": "document", "source": {
        "type": "file", "file_id": resource.get("file_id"), "mount_path": resource.get("mount_path"),
    }}]}) for resource in resources if resource.get("type") == "file")
    for turn, event in inputs:
        for block in event.get("content") or []:
            if block.get("type") == "text":
                continue
            source = block.get("source") or {}
            ident = str(source.get("file_id") or "")
            record = {}
            try:
                if source.get("type") == "base64":
                    data = base64.b64decode(source["data"], validate=True)
                elif source.get("type") == "text":
                    data = str(source.get("data") or "").encode()
                elif ident:
                    data, record = await download_original_file(client, ident, 20 * 1024 * 1024)
                elif source.get("type") == "url" and source.get("url"):
                    data = await download_url(client, source["url"], 20 * 1024 * 1024)
                else:
                    # URL attachments need explicit archived bytes; do not invent inputs.
                    raise ValueError("External attachment bytes are unavailable")
                sha = hashlib.sha256(data).hexdigest()
                if sha in seen:
                    continue
                if len(data) > 20 * 1024 * 1024 or total + len(data) > 80 * 1024 * 1024 or len(output) >= 100:
                    raise ValueError("Input material limit exceeded")
                seen.add(sha)
                total += len(data)
                saved = await save_object(services, tenant_id, "materials", data)
                mime = (source.get("media_type")
                        or record.get("mime_type")
                        or mimetypes.guess_type(urlsplit(source.get("url") or "").path)[0]
                        or "application/octet-stream")
                filename = PurePosixPath(str(record.get("filename") or "")).name
                if filename.startswith(".") or any(c in filename for c in ":\\"):
                    filename = ""
                output.append({"path": source.get("mount_path") or f"uploads/{filename or ident or sha[:20]}", **saved,
                               "content_b64": base64.b64encode(data).decode(),
                               "media_type": mime, "input_type": block.get("type"),
                               **({"source_turn": turn} if turn is not None else {}),
                               **({"source_url_hash": hashlib.sha256(source["url"].encode()).hexdigest()}
                                  if source.get("type") == "url" else {}),
                               **({"fps": source["fps"]} if "fps" in source else {}),
                               "original_file_id": ident})
            except TaskAttemptStopped:
                raise
            except (ValueError, KeyError, RuntimeError, httpx.HTTPError) as exc:
                reason = exc.code if isinstance(exc, MAError) else (
                    "input_download_transport_failed" if isinstance(exc, httpx.HTTPError)
                    else "input_bytes_unavailable_or_limit_exceeded")
                missing.append({"file_id": ident, "input_type": block.get("type"), "reason": reason})
    return output, missing


async def download_original_file(client, file_id, limit):
    """Ask the Files API for a fresh signed URL and verify downloaded metadata."""
    identity = None
    for attempt in range(2):
        record = await client.request(
            "GET", f"files/{file_id}", headers={"X-Ark-PreSignedURL-ExpiresAfter": "86400"},
        )
        actual_id, size = record.get("id"), record.get("bytes")
        metadata = actual_id, size, record.get("filename")
        if (actual_id and actual_id != file_id) or (identity is not None and metadata != identity):
            raise MAError(409, "FileMetadataChanged")
        identity = metadata
        if type(size) is int and size > limit:
            raise MAError(413, "FileDownloadTooLarge")
        url = record.get("download_url")
        if not url:
            raise MAError(404, "FileDownloadURLUnavailable")
        try:
            content = await download_url(client, url, limit)
        except MAError as exc:
            if attempt or exc.status not in {401, 403}:
                raise
            continue
        if type(size) is int and size != len(content):
            raise MAError(409, "FileSizeMismatch")
        return content, record


async def download_url(client, url, limit):
    for attempt in range(3):
        try:
            return await _download_url(client, url, limit)
        except (MAError, httpx.HTTPError) as exc:
            if attempt == 2 or (isinstance(exc, MAError) and exc.status < 500 and exc.status != 429):
                raise
            await asyncio.sleep(0.25 * (2 ** attempt))


async def _download_url(client, url, limit):
    from teamEvolver.managed_agents.client import MAError, _bounded, validate_url
    for _ in range(5):
        validate_url(url.split("?", 1)[0], allow_loopback=client.allow_loopback)
        async with client.download_http.stream("GET", url) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                url = str(response.url.join(response.headers.get("location", "")))
                continue
            if response.status_code != 200:
                raise MAError(response.status_code, "FileDownloadFailed")
            return await _bounded(response, limit)
    raise MAError(502, "DownloadRedirectLimit")


async def collect_one(task, services, client, connection, session_id, excluded):
    repo, config = MARepository(services.tx), connection["config"]
    if session_id in excluded:
        return "replay_excluded"
    try:
        session = await client.request("GET", f"sessions/{session_id}")
    except MAError as exc:
        if exc.status != 404:
            raise
        # Remote retention/deletion is per Session, not a failed connection.
        # Keep accepted range provenance and retry on subsequent collections.
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            cursor = await repo.cursor(conn, task.subject_id, session_id)
            await repo.save_cursor(
                conn, tenant_id=task.tenant_id, connection_id=task.subject_id, session_id=session_id,
                record={**((cursor or {}).get("record") or {}), "status": "unavailable",
                        "last_pulled_at": datetime.now(timezone.utc).isoformat(), "error": "ma_session_not_found"},
            )
        return "unavailable"
    tags = tag_values(session.get("tags"))
    if any(str(tag).startswith("te-replay:") for tag in tags):
        return "replay_excluded"
    main, all_events, children_done = await session_events(client, session_id)
    end = stable_end(main)
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        cursor = await repo.cursor(conn, task.subject_id, session_id)
    previous = (cursor or {}).get("record") or {}
    record = {**previous, "status": session.get("status"), "last_pulled_at": datetime.now(timezone.utc).isoformat()}
    record.pop("error", None)
    formal_session_id = "session_ma_" + digest([task.subject_id, session_id])[:32]
    purpose = "internal_test" if any(str(tag).startswith("te-test:") for tag in tags) else "business"
    first_message = next((e for e in main if e.get("type") == "user.message" and not e.get("session_thread_id")), {})
    if first_message.get("processed_at"):
        record.setdefault("business_time", first_message["processed_at"])
    record.update(title=str(session.get("title") or "").strip()[:120], purpose=purpose)
    events_hash = digest(all_events)
    if not end or not children_done or session.get("status") in {"running", "rescheduling", "requires_action"}:
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            await repo.save_cursor(conn, tenant_id=task.tenant_id, connection_id=task.subject_id,
                                   session_id=session_id, record=record)
        return "active"
    migrating_legacy_ranges = (
        previous.get("end_event_id") == end["id"]
        and previous.get("formal_session_id") != formal_session_id
    )
    refresh_projection = bool(previous) and previous.get("projection_revision") != PROJECTION_REVISION
    same_boundary = previous.get("end_event_id") == end["id"]
    attribution = [str(t)[len(config["user_tag_prefix"]):] for t in tags
                   if str(t).startswith(config["user_tag_prefix"])]
    if len(set(attribution)) > 1:
        raise ValueError("Conflicting MA user attribution tags")
    root_thread = root_thread_id(main)
    submission = submission_metadata(
        {"session_id": formal_session_id, "title": session.get("title"), "turns": turns(main, root_thread=root_thread)},
        tagged_user_id=attribution[0] if attribution else "", default_user_id=config["default_user_id"],
    )
    if (same_boundary and not migrating_legacy_ranges and not refresh_projection
            and previous.get("events_hash") == events_hash):
        if (previous.get("submission_revision") != SUBMISSION_REVISION
                or any(previous.get(key) != value for key, value in submission.items())):
            from session_ingestion.commands import correct_ma_submission
            await correct_ma_submission(
                services, tenant_id=task.tenant_id, connection_id=task.subject_id,
                parent_session_id=session_id, metadata=submission,
                ingestion_ids=[str(previous.get("job_id") or "").removesuffix(":session.normalize")],
            )
            record.update(submission)
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            await repo.save_cursor(conn, tenant_id=task.tenant_id, connection_id=task.subject_id,
                                   session_id=session_id, record=record)
        return "unchanged"
    last = None if migrating_legacy_ranges or refresh_projection or same_boundary else previous.get("end_event_id")
    if last and last not in {e["id"] for e in main}:
        raise ValueError("Previously accepted MA range boundary has expired")
    index = next((i + 1 for i, e in enumerate(main) if e["id"] == last), 0)
    end_index = next(i + 1 for i, e in enumerate(main) if e["id"] == end["id"])
    new_main = main[index:end_index]
    accepted_main = main[:end_index]
    range_start_time = str(new_main[0].get("processed_at") or "") if new_main else ""
    session_start_time = str(accepted_main[0].get("processed_at") or "") if accepted_main else ""
    range_ids = {e["id"] for e in new_main}
    new_events = [e for e in all_events if e["id"] in range_ids or
                  (e.get("session_thread_id")
                   and range_start_time <= str(e.get("processed_at") or ""))]
    accepted_ids = {e["id"] for e in accepted_main}
    accepted_events = [e for e in all_events if e["id"] in accepted_ids or
                       (e.get("session_thread_id")
                        and session_start_time <= str(e.get("processed_at") or ""))]
    resource_rows = []
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        resource_rows = await repo.all_resources(conn, task.subject_id, kind="skill")
    # Candidate targets have no remote Skill ID until they are published.
    skill_names = {r["record"]["id"]: r["logical_name"] for r in resource_rows if r["record"].get("id")}
    runtime = await runtime_snapshot(client, session)
    binding = config.get("runtime_binding") or {}
    working = str(binding.get("working_directory") or "").rstrip("/")
    skill_paths = {
        working + "/" + str(path.get("workspace_prefix") or "").strip("/") + "/": binding["skill_name"]
        for path in binding.get("paths") or []
        if working and binding.get("skill_name") and path.get("workspace_prefix")
    }
    new_turns = turns(new_events, skill_names, skill_paths, root_thread=root_thread)
    if not new_turns or not any(t.get("response_text") or len(t["messages"]) > 1 for t in new_turns):
        return "empty"
    projected = turns(accepted_events, skill_names, skill_paths, root_thread=root_thread)
    user_id = submission["user_id"]
    raw = await save_object(services, task.tenant_id, "events", canonical(accepted_events).encode())
    source_materials, missing = await materials(
        client, accepted_main, services, task.tenant_id, session.get("resources") or [],
    )
    available = []
    for agent in (runtime.get("agent_graph") or {}).get("agents", {}).values():
        for ref in agent.get("skills") or []:
            name = next((r["logical_name"] for r in resource_rows if r["record"].get("id") == ref.get("skill_id")), "")
            if name:
                available.append({"name": name, "source": "configured", "used": False})
    for turn in projected:
        turn["skill_refs"] = available + turn["skill_refs"]
    runtime.update({"type": "managed-agents", "connection_id": task.subject_id,
                    "connection_revision": connection["revision"], "materials_missing": missing})
    range_id = "ma-range:" + digest([task.subject_id, session_id, end["id"]])[:40]
    envelope = {
        "schema_version": "teamevolver.agent-session.v2", "protocol_version": "2.0",
        "session_id": formal_session_id, "source": "managed-agents", "runtime": runtime,
        "title": str(session.get("title") or "").strip()[:120],
        "runtime_context": {"user_id": user_id, "account_id": task.tenant_id,
                            "source_session_id": session_id, "connection_id": task.subject_id,
                            "formal_session_id": formal_session_id,
                            **({"root_thread_id": root_thread} if root_thread else {}),
                            "resources": session.get("resources") or [],
                            "user_attribution": submission["user_attribution"]},
        "turns": projected, "messages": [m for t in projected for m in t["messages"]],
        "business_time": projected[0]["timestamp"], "timestamp": projected[0]["timestamp"],
        "source_materials": source_materials, "metrics": metrics(accepted_events),
        "meta": {"ma_connection_id": task.subject_id, "ma_parent_session_id": session_id,
                 "ma_range_id": range_id, "ma_end_event_id": end["id"],
                 "business_time": projected[0]["timestamp"], "pulled_at": record["last_pulled_at"],
                 "user_id": user_id, "user_attribution": submission["user_attribution"],
                 "raw_events": raw, "purpose": purpose},
    }
    envelope = apply_submission(envelope, submission)
    job = await services.extras["ma_accept_session"](
        tenant_id=task.tenant_id, source="pull", external_id=range_id, user_id=user_id, account_id=task.tenant_id,
        session=envelope, business_time=projected[0]["timestamp"],
        dedupe_key=f"{range_id}:{PROJECTION_REVISION}:{events_hash}" + (":migrate" if refresh_projection else ""),
    )
    record.update({"end_event_id": end["id"], "range_id": range_id, "formal_session_id": formal_session_id,
                   "projection_revision": PROJECTION_REVISION, "events_hash": events_hash,
                   "job_id": job.job_id,
                   "business_time": projected[0]["timestamp"], **submission})
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        await repo.save_cursor(conn, tenant_id=task.tenant_id, connection_id=task.subject_id,
                               session_id=session_id, record=record)
    return "duplicate" if job.dedupe else "accepted"


async def _freeze_page(task, services, client, connection, request, checkpoint):
    repo = MARepository(services.tx)
    explicit = request.get("session_ids")
    if explicit is not None and (not isinstance(explicit, list) or len(explicit) > 100):
        raise ValueError("session_ids must contain at most 100 Sessions")
    known, ids, next_page = [], list(explicit or []), None
    if explicit is None:
        checkpoint.setdefault("from_timestamp", request.get("from_timestamp") or
                              (datetime.now(timezone.utc) - timedelta(days=7)).isoformat())
        if not checkpoint.get("known_complete"):
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                known = await repo.cursors(conn, task.subject_id, after=checkpoint.get("known_after", ""), limit=51)
        if not checkpoint.get("remote_complete"):
            response = await client.page("sessions", agent_id=connection["config"]["entry_agent_id"],
                                         **({"page": checkpoint["page"]} if checkpoint.get("page") else {}), limit=50)
            since, until = checkpoint["from_timestamp"], request.get("to_timestamp") or "\uffff"
            ids.extend(s["id"] for s in response.get("data", []) if since <= str(s.get("created_at") or "") <= until)
            next_page = response.get("next_page")
        ids.extend(c["session_id"] for c in known[:50])
    return {"session_ids": list(dict.fromkeys(ids))[:100], "next_page": next_page,
            "next_known_after": known[49]["session_id"] if len(known) > 50 else ""}


async def collect_connection(task, services, client, connection, operation):
    """Process one frozen page in resumable slices; yield only between Sessions."""
    started = time.monotonic()
    repo, checkpoint, request = MARepository(services.tx), operation["checkpoint"], operation["input"]["request"]
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        excluded = await repo.replay_session_ids(conn, task.subject_id)
    page = checkpoint.get("session_page")
    if page is None:
        page = await _freeze_page(task, services, client, connection, request, checkpoint)
        checkpoint["session_page"] = page
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            await repo.checkpoint(conn, task.task_id, checkpoint)
    counts = dict(checkpoint.get("counts") or {})
    done = set(checkpoint.get("completed") or [])
    remaining = [sid for sid in page["session_ids"] if sid not in done]
    resource_key = connection_resource(task.subject_id)
    for index, ident in enumerate(remaining):
        status = await collect_one(task, services, client, connection, ident, excluded)
        counts[status] = counts.get(status, 0) + 1
        checkpoint.setdefault("completed", []).append(ident)
        checkpoint["counts"] = counts
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            await repo.checkpoint(conn, task.task_id, checkpoint)
            if index + 1 < len(remaining) and (time.monotonic() - started >= COLLECTION_SLICE_SECONDS
                    or await services.tasks.has_ready_resource_peer(conn, task, resource_key=resource_key)):
                return None  # The page and all completed Sessions are durable before releasing the lease.
    next_page, known_after = page["next_page"], page["next_known_after"]
    result = {"counts": counts, "next_page": next_page, "more_known": bool(known_after)}
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        await repo.checkpoint(conn, task.task_id, checkpoint, result)
        await repo.operation_status(conn, task.subject_id, "ma.collect")
        if next_page or known_after:
            progress = {"page": next_page, "remote_complete": not next_page, "known_after": known_after,
                        "known_complete": not known_after, "from_timestamp": checkpoint["from_timestamp"]}
            follow = await enqueue(conn, services, tenant_id=task.tenant_id, connection_id=task.subject_id,
                                   kind="ma.collect", body={**request, "page": next_page},
                                   operation_id="ma-collect:" + digest([task.task_id, progress])[:40])
            await repo.checkpoint(conn, follow["job_id"], progress)
    return result
