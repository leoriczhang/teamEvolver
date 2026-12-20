"""Immutable batch receipts, one versioned analysis input per native conversation."""
from __future__ import annotations

import copy
import re
from dataclasses import replace
from datetime import datetime, timezone

from .projections import session_list_meta
from .repository import SessionIngestionRepository
from .schemas import IngestionTaskPayload, session_payload_hash


def identity(user, runtime, source):
    if not user or not runtime or runtime == "managed-agents" or not re.fullmatch("[0-9a-f]{64}", str(source)):
        return None
    return "conversation_" + session_payload_hash([user, runtime, source])


async def lock(conn, tenant, owner):
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", f"{tenant}:conversation:{owner}")


def revision(inputs):
    return session_payload_hash([(r["session_id"], r["content_hash"]) for r in inputs])


async def inputs_for(conn, schema, owner):
    rows = await conn.fetch(
        f"SELECT session_id,content_hash,content_ref FROM {schema}.sessions WHERE source='push' "
        "AND meta->>'analysis_owner'=$1 ORDER BY session_id", owner)
    return [dict(r) for r in rows]


async def schedule(conn, services, payload, runtime, fingerprint):
    """Caller holds the conversation lock. Adopt legacy archives without modifying their bytes."""
    schema, tenant = services.tx.pool.schema, payload.tenant_id
    owner = identity(payload.user_id, runtime, fingerprint)
    if not owner:
        raise ValueError("Missing native conversation identity")
    await conn.execute(
        f"UPDATE {schema}.sessions SET meta=meta||jsonb_build_object('analysis_owner',$1::text) "
        "WHERE source='push' AND user_id=$2 AND meta->>'runtime_type'=$3 AND meta->>'client_source_id'=$4 "
        "AND meta->>'analysis_owner' IS DISTINCT FROM $1", owner, payload.user_id, runtime, fingerprint)
    inputs = await inputs_for(conn, schema, owner)
    if not inputs:
        raise ValueError("No batch receipts for conversation")
    digest = revision(inputs)
    iid = "cv_" + session_payload_hash([owner, digest])
    repo = SessionIngestionRepository(services.tx)
    if await repo.get_ingestion(conn, ingestion_id=iid):
        return iid
    ref = f"ingest/{tenant}/{iid}.json"
    manifest = {"inputs": inputs, "runtime": runtime, "source": fingerprint}
    task = replace(payload, ingestion_id=iid, external_id=owner, payload_ref=ref, payload_hash=session_payload_hash(
        manifest), pull={"client_conversation": owner, "revision": digest})
    await services.extras["session_payloads"].put_envelope(conn, tenant, ref, task, manifest)
    await repo.accept(conn, tenant_id=tenant, ingestion_id=iid, external_id=owner, source="push",
                      user_id=payload.user_id, task_id=f"{iid}:session.split", payload_hash=task.payload_hash,
                      payload_ref=ref, config_revision=task.config_revision, dedupe_key=iid)
    await services.tasks.enqueue(conn, tenant_id=tenant, task_id=f"{iid}:session.split", kind="session.split",
                                subject_type="ingestion", subject_id=iid, payload_ref=ref,
                                payload_hash=task.payload_hash,
                                config_revision=task.config_revision, schema_version=task.schema_version)
    await conn.execute(f"UPDATE {schema}.sessions SET meta=meta||'{{\"analysis_pending\":true}}'::jsonb "
                       "WHERE session_id=$1 AND source='conversation'", owner)
    return iid


async def store_batch(conn, services, payload, session, ref, digest):
    runtime = (session.get("runtime") or {}).get("type")
    fingerprint = (session.get("runtime_context") or {}).get("client_source_id")
    owner = identity(payload.user_id, runtime, fingerprint)
    if payload.source != "push" or not owner:
        return False
    await lock(conn, payload.tenant_id, owner)
    repo = SessionIngestionRepository(services.tx)
    await repo.write_session(conn, tenant_id=payload.tenant_id, session_id="session_" + payload.ingestion_id,
                             ingestion_id=payload.ingestion_id, source="push", external_id=payload.external_id,
                             user_id=payload.user_id, account_id=payload.account_id,
                             content_ref=ref, content_hash=digest,
                             meta={**session_list_meta(session), "analysis_owner": owner},
                             business_time=session.get("business_time") or session.get("timestamp"))
    await repo.record_stage(conn, tenant_id=payload.tenant_id, ingestion_id=payload.ingestion_id, stage="archive",
                            status="succeeded", result_ref=ref,
                            detail={"scope": "transport", "analysis_session": owner})
    await repo.set_status(conn, ingestion_id=payload.ingestion_id, status="archived")
    await schedule(conn, services, payload, runtime, fingerprint)
    return True


def current_request(payload):
    if payload.ingestion_id.startswith("cv_") and payload.source == "push":
        return payload.pull.get("client_conversation")
    return None


async def still_current(conn, services, payload):
    owner = current_request(payload)
    await lock(conn, payload.tenant_id, owner)
    return revision(await inputs_for(conn, services.tx.pool.schema, owner)) == payload.pull["revision"]


def _time(value):
    try:
        if isinstance(value, (float, int)):
            return datetime.fromtimestamp(value, timezone.utc)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo:
            return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError, OSError):
        pass
    return datetime.max.replace(tzinfo=timezone.utc)


def assemble(payload, manifest, load):
    """Read actual turns; remove only provable overlaps and retain all original citations."""
    owner = current_request(payload)
    if (owner != identity(payload.user_id, manifest["runtime"], manifest["source"])
            or revision(manifest["inputs"]) != payload.pull["revision"]):
        raise ValueError("Conversation manifest does not match the pinned revision")
    records, strong_for, agents, used = [], {}, {}, []
    times = []
    for item in manifest["inputs"]:
        original = load(item["content_ref"])
        if (session_payload_hash(original) != item["content_hash"] or
                (original.get("runtime") or {}).get("type") != manifest["runtime"] or
                (original.get("runtime_context") or {}).get("client_source_id") != manifest["source"]):
            raise ValueError("Conversation source changed")
        fallback = original.get("business_time") or original.get("timestamp")
        if fallback:
            times.append(fallback)
        used.extend(name for name in original.get("used_skills") or [] if name not in used)
        for aid, agent in ((original["runtime"].get("agent_graph") or {}).get("agents") or {}).items():
            dest = agents.setdefault(aid, {**agent, "skills": []})
            dest["skills"].extend(ref for ref in agent.get("skills") or [] if ref not in dest["skills"])
        for index, turn in enumerate(original["turns"], 1):
            body = {k: v for k, v in turn.items() if k not in ("turn_num", "client_turn_id", "archive_sources")}
            signed = bool(turn.get("timestamp") and turn.get("prompt_text") and turn.get("response_text"))
            signature = session_payload_hash(body)
            key = turn.get("client_turn_id") or None
            if key and signed:
                strong_for.setdefault(signature, set()).add(key)
            records.append((turn, signature, signed, key, item["session_id"], index, fallback))
    merged = {}
    for turn, sig, signed, key, sid, index, fallback in records:
        if not key and signed and len(strong_for.get(sig, ())) == 1:
            key = next(iter(strong_for[sig]))
        # Changed content for a repeated native ID stays visible instead of silently picking a winner.
        token = (key, sig) if key or signed else (sid, index)
        citation = {"session_id": sid, "turn_num": turn.get("turn_num") or index}
        if token in merged and not any(c["session_id"] == sid for c in merged[token][1]["archive_sources"]):
            merged[token][1]["archive_sources"].append(citation)
            continue
        if token in merged:
            token = (sid, index)
        order = (_time(turn.get("timestamp") or fallback), _time(fallback), sid, index)
        merged[token] = (order, {**copy.deepcopy(turn), "archive_sources": [citation]})
    turns = [{**turn, "turn_num": n} for n, (_, turn) in enumerate(sorted(merged.values(), key=lambda t: t[0]), 1)]
    if not turns:
        raise ValueError("Empty conversation input")
    runtime = {"type": manifest["runtime"]}
    if agents:
        runtime["agent_graph"] = {"entry_agent_id": next(iter(agents)), "agents": agents}
    return {"session_id": owner, "user_id": payload.user_id, "runtime": runtime,
            "schema_version": "teamevolver.agent-session.v2", "protocol_version": "2.0",
            "runtime_context": {"user_id": payload.user_id, "client_source_id": manifest["source"]}, "turns": turns,
            "used_skills": used,
            "business_time": max(times, key=_time) if times else None,
            "meta": {"analysis_revision": payload.pull["revision"], "analyzed_batches": len(manifest["inputs"])}}


async def backfill(services, tenant):
    """Repeatable, tenant-scoped adoption. Only original client archives with a verified native ID."""
    schema = services.tx.pool.schema
    async with services.tx.tenant_tx(tenant) as conn:
        groups = await conn.fetch(
            f"SELECT user_id,meta->>'runtime_type' rt,meta->>'client_source_id' fp FROM {schema}.sessions "
            "WHERE source='push' AND user_id<>'' AND meta->>'client_source_id' ~ '^[0-9a-f]{64}$' "
            "AND coalesce(meta->>'runtime_type','') NOT IN ('','managed-agents') "
            "AND NOT meta ? 'analysis_owner' GROUP BY 1,2,3 ORDER BY count(*) DESC")
        prompts = await services.extras["session_prompt_config"](conn)
    jobs = []
    for user, runtime, fp in groups:
        payload = IngestionTaskPayload("session-ingestion.v1", "push", "", tenant, "", user, "",
                                       prompt_config=prompts)
        async with services.tx.tenant_tx(tenant) as conn:
            await lock(conn, tenant, identity(user, runtime, fp))
            jobs.append(await schedule(conn, services, payload, runtime, fp))
    return jobs
