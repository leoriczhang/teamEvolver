"""Recover corroboration for a new, unbound developer conversation without reopening old work."""
from __future__ import annotations

import json

from team_skills.evolution.repository import digest
from team_skills.evolution.session_processing import evidence_counts, evidence_gap


async def recall_batch(conn, repo, config, tenant):
    # Use only canonical, analyzed conversations. Raw reporting batches and MA
    # ranges have different identity/version rules and must never fill this gap.
    schema = repo.schema
    eligible = (
        "s.source='conversation' AND s.decision='valuable' AND s.content_ref<>'' AND s.content_hash<>'' "
        "AND NOT (s.meta ? 'analysis_owner' OR s.meta ? 'analysis_pending' OR s.meta ? 'ma_connection_id') "
        "AND s.meta->>'runtime_type' NOT IN ('','managed-agents') AND s.meta->'used_skills'='[]'::jsonb"
    )
    columns = ("s.session_id,s.content_hash,s.user_id AS user_alias,s.meta->>'runtime_type' AS runtime_type,"
               "jsonb_build_object('user_attribution',s.meta->>'user_attribution')::text AS attribution")
    limit = min(200, int(config.get("evolution_max_sessions")))
    if limit < 2:
        return None
    anchors = await conn.fetch(
        f"SELECT {columns} FROM {schema}.sessions s WHERE {eligible} AND NOT EXISTS "
        f"(SELECT FROM {schema}.skill_evolution_sessions e WHERE (e.session_id,e.content_hash)="
        "(s.session_id,s.content_hash)) ORDER BY s.ingested_at,s.session_id LIMIT $1", limit,
    )
    for anchor in anchors:
        history = await conn.fetch(
            f"SELECT {columns} FROM {schema}.sessions s JOIN {schema}.skill_evolution_sessions e "
            f"USING (tenant_id,session_id,content_hash) WHERE {eligible} AND s.meta->>'runtime_type'=$1 "
            "ORDER BY s.business_time DESC NULLS LAST,s.session_id LIMIT $2", anchor["runtime_type"], limit - 1,
        )
        pool = [{**r, "meta": json.loads(r["attribution"])} for r in (anchor, *history)]
        if not history or evidence_gap(pool, config, counts=evidence_counts(pool, config)):
            continue
        hashes = {s["session_id"]: s["content_hash"] for s in pool}
        recall = {"anchor": anchor["session_id"], "hashes": hashes}
        command = "evolve:recall:" + digest([config.revision, recall])
        if not await repo.has_command(conn, tenant, command):
            return command, recall
    return None


def corroborated(methods, anchor):
    return [m for m in methods if anchor in {e["session_id"] for e in m["evidence"]}
            and any(e["session_id"] != anchor for e in m["evidence"])]


async def recalled_inputs(conn, repo, tx, payload):
    from .evidence_range import range_inputs
    recall = payload["history_recall"]
    hashes = recall["hashes"]
    rows = await range_inputs(conn, repo, tx, {**payload, "session_ids": list(hashes), "reprocess": True})
    used = await repo.consumed(conn, rows)
    selected = [r for r in rows if hashes.get(r["session_id"]) == r["content_hash"]
                and (((r["session_id"], r["content_hash"]) in used) == (r["session_id"] != recall["anchor"]))]
    return selected if len(selected) == len(hashes) else []
