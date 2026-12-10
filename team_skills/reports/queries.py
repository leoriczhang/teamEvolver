"""Read releases and the consolidated Candidates that remained at the report cutoff."""

from __future__ import annotations

from session_ingestion.queries import SessionQueries
from team_skills.candidates.change_evidence import prompt_changes
from team_skills.evolution.repository import unpack


class DailyReportQueries:
    def __init__(self, tx):
        self.schema = tx.pool.schema
        self.sessions = SessionQueries(tx)

    async def read(self, conn, *, tenant_id, start, end, limit, offset):
        timeline = f"{self.schema}.skill_candidate_events"
        events = await conn.fetch(
            f"""
            WITH touched AS (
                SELECT DISTINCT candidate_id
                FROM {timeline}
                WHERE tenant_id=$1 AND created_at >= $2 AND created_at < $3
                  AND (kind IN ('created','revised') OR (kind='transition' AND to_status='published'))
            ), outputs AS (
                SELECT t.candidate_id, rev.revision, rev.detail AS revision_detail, rev.actor AS revision_actor,
                       st.to_status,
                       CASE WHEN st.to_status='published' THEN st.seq ELSE rev.seq END AS seq,
                       CASE WHEN st.to_status='published' THEN st.created_at ELSE rev.created_at END AS created_at,
                       CASE WHEN st.to_status='published' THEN st.detail ELSE '{{}}'::jsonb END AS release,
                       CASE WHEN st.to_status='published' THEN st.actor END AS release_actor
                FROM touched t
                JOIN LATERAL (
                    SELECT seq, created_at, actor, detail, to_status
                    FROM {timeline}
                    WHERE tenant_id=$1 AND candidate_id=t.candidate_id AND created_at<$3 AND to_status<>''
                    ORDER BY seq DESC LIMIT 1
                ) st ON true
                JOIN LATERAL (
                    SELECT seq, created_at, actor, detail, revision
                    FROM {timeline}
                    WHERE tenant_id=$1 AND candidate_id=t.candidate_id AND created_at<$3
                      AND kind IN ('created','revised')
                    ORDER BY seq DESC LIMIT 1
                ) rev ON true
                WHERE (st.to_status='published' AND st.created_at >= $2)
                   OR (st.to_status IN ('open','validating') AND rev.created_at >= $2)
            ), page AS (
                SELECT *, count(*) OVER () AS total
                FROM outputs
                ORDER BY (to_status='published') DESC, created_at DESC, candidate_id LIMIT $4 OFFSET $5
            )
            SELECT e.*, c.skill_name,
                   CASE WHEN e.revision=c.revision THEN c.base_version END AS current_base_version,
                   CASE WHEN e.revision=c.revision THEN jsonb_build_object(
                        'session_ids',c.detail->'session_ids','experience_batch',c.detail->'experience_batch',
                        'historical_replay',c.detail->'historical_replay') END AS current_sources,
                   CASE WHEN e.revision=c.revision AND e.revision_detail->>'tree_sha256'=c.tree_sha256
                        THEN c.detail->'bundle_diff' END AS current_diff,
                   CASE WHEN e.revision=c.revision AND e.revision_detail->>'tree_sha256'=c.tree_sha256
                        THEN jsonb_build_object('rationale',c.detail->'rationale',
                                                 'edit_summary',c.detail->'edit_summary') END AS current_summary,
                   frozen.detail AS frozen_detail, verified.detail AS verdict_detail
            FROM page e
            JOIN {self.schema}.skill_candidates c ON c.tenant_id=$1 AND c.candidate_id=e.candidate_id
            LEFT JOIN LATERAL (
                SELECT jsonb_build_object('rationale',v.payload->'detail'->'rationale',
                    'edit_summary',v.payload->'detail'->'edit_summary','base_version',v.payload->'base_version',
                    'session_ids',v.payload->'detail'->'session_ids','bundle_diff',v.payload->'detail'->'bundle_diff',
                    'experience_batch',v.payload->'detail'->'experience_batch') AS detail
                FROM {self.schema}.skill_commands v
                WHERE e.revision <> c.revision AND v.tenant_id=$1 AND v.kind='skill.validate'
                  AND v.payload->>'candidate_id'=e.candidate_id AND v.payload->>'revision'=e.revision::text
                  AND v.payload->>'tree_sha256'=e.revision_detail->>'tree_sha256'
                  AND v.created_at < $3
                ORDER BY v.created_at, v.command_id LIMIT 1
            ) frozen ON true
            LEFT JOIN LATERAL (
                SELECT r.detail FROM {timeline} r
                WHERE r.tenant_id=$1 AND r.candidate_id=e.candidate_id AND r.revision=e.revision
                  AND r.kind='verdict' AND r.created_at < $3
                  AND (e.to_status <> 'published' OR r.seq < e.seq)
                ORDER BY r.seq DESC LIMIT 1
            ) verified ON true
            ORDER BY (e.to_status='published') DESC, e.created_at DESC, e.candidate_id
            """,
            tenant_id, start, end, limit, offset,
        )
        items = [_event(row) for row in events]
        if items:
            ids = {sid for item in items for sid in item["source_ids"]}
            sources = await self.sessions.report_sources(conn, sorted(ids))
            for item in items:
                refs = [sources.get(sid, {"session_id": sid}) for sid in item.pop("source_ids")]
                refs.sort(key=lambda ref: (ref.get("business_time") is not None, str(ref.get("business_time"))),
                          reverse=True)
                unique = {}
                for ref in refs:
                    key = (ref.get("connection_id"), ref.get("native_session_id") or ref["session_id"])
                    unique.setdefault(key, ref)
                item["sources"] = list(unique.values())
        return {"activity_count": events[0]["total"] if events else 0, "events": items}

    async def experience_bodies(self, conn, tenant_id, hashes):
        rows = await conn.fetch(
            f"SELECT sha256, substring(content FOR 7200) AS content FROM {self.schema}.skill_blobs "
            "WHERE tenant_id=$1 AND sha256=ANY($2::text[])",
            tenant_id, hashes,
        )
        return {row["sha256"]: bytes(row["content"]).decode("utf-8", errors="ignore") for row in rows}


def _event(row):
    release = unpack(row["release"])
    verdict = unpack(row["verdict_detail"]) or {}
    output = {k: row[k] for k in ("candidate_id", "seq", "revision", "created_at", "skill_name")}
    output.update(kind="published" if row["to_status"] == "published" else "candidate",
                  candidate_status=row["to_status"], actor=row["revision_actor"], published_by=row["release_actor"],
                  published_version=release.get("published_version"), verdict=verdict.get("verdict"),
                  validation_method=verdict.get("validation_method"))
    revision = unpack(row["revision_detail"]) or {}
    frozen = unpack(row["frozen_detail"]) or {}
    current = unpack(row["current_sources"]) or {}
    changes = revision.get("prompt_changes")
    tree = revision.get("tree_sha256", "")
    current_diff = unpack(row["current_diff"])
    if changes is None and current_diff is not None:
        changes = prompt_changes(
            {**unpack(row["current_summary"]), "bundle_diff": current_diff}, tree_sha256=tree,
        )
    if changes is None and row["frozen_detail"] is not None:
        changes = prompt_changes(frozen, tree_sha256=tree)
    if changes and "brief_evidence" not in changes:
        # Only reuse a fuller archive if it represents the same exact comparison.
        for candidate in ({"bundle_diff": current_diff}, frozen):
            diff = candidate.get("bundle_diff") or {}
            if diff.get("before_tree_sha256") == changes.get("before_tree_sha256"):
                richer = prompt_changes(candidate, tree_sha256=tree)
                if richer:
                    changes = {**changes, "brief_evidence": richer["brief_evidence"]}
                    break
    experience = revision.get("experience_batch") or frozen.get("experience_batch") or current.get(
        "experience_batch",
    ) or {}
    paths = {file["path"] for file in (changes or {}).get("files", [])}
    added_experiences = (changes or {}).get("brief_evidence", {}).get("added_experiences", [])
    paths.update(file["path"] for file in added_experiences)
    ids = set(revision["report_source_ids"] if "report_source_ids" in revision
              else frozen.get("session_ids") or current.get("session_ids") or [])
    ids.update(source["session_id"] for entry in experience.get("sources", [])
               if not paths or entry.get("path") in paths
               for source in entry.get("sources", []) if source.get("session_id"))
    output.update(prompt_changes=changes,
                  base_version=revision.get("base_version", frozen.get("base_version") or row["current_base_version"]),
                  historical_replay=current.get("historical_replay"), source_ids=sorted(ids))
    return output
