"""Read the daily Skill Evolution activity and the evidence for each revision."""

from __future__ import annotations

from datetime import timedelta

from session_ingestion.queries import SessionQueries
from team_skills.candidates.change_evidence import prompt_changes
from team_skills.evolution.repository import unpack


class DailyReportQueries:
    def __init__(self, tx):
        self.schema = tx.pool.schema
        self.sessions = SessionQueries(tx)

    async def _counts(self, conn, tenant_id, start, end):
        valuable = await self.sessions.valuable_activity(conn, tenant_id=tenant_id, start=start, end=end)
        consumed = await conn.fetchval(
            f"SELECT count(DISTINCT session_id) FROM {self.schema}.skill_evolution_sessions "
            "WHERE tenant_id=$1 AND consumed_at >= $2 AND consumed_at < $3",
            tenant_id, start, end,
        )
        return {"valuable": valuable, "consumed_sessions": consumed}

    async def read(self, conn, *, tenant_id, start, end, section, limit, offset, summary_keys=None):
        brief = section == "brief"
        counts = {} if brief else await self._counts(conn, tenant_id, start, end)
        changes = "(kind IN ('created','revised') AND actor='evolution')"
        outcomes = """(
            kind='verdict'
            OR (kind='transition' AND to_status='published')
            OR (kind='feedback' AND detail ? 'validation_acceptance')
        )"""
        if brief:
            start -= timedelta(days=1)
            event_filter = f"""({outcomes} OR (kind IN ('created','revised') AND
                (actor IN ('evolution','experience-distillation') OR detail ? 'experience_batch')))"""
        else:
            event_filter = changes if section == "changes" else outcomes
        args = (tenant_id, start, end, limit, offset)
        if summary_keys is not None:
            event_filter += " AND (candidate_id || ':' || seq::text) = ANY($6::text[])"
            args += (summary_keys,)
        events = await conn.fetch(
            f"""
            WITH page AS (
                SELECT *, count(*) OVER () AS total
                FROM {self.schema}.skill_candidate_events
                WHERE tenant_id=$1 AND created_at >= $2 AND created_at < $3 AND {event_filter}
                ORDER BY created_at DESC, candidate_id, seq DESC LIMIT $4 OFFSET $5
            )
            SELECT e.candidate_id, e.seq, e.kind, e.revision, e.created_at, e.total,
                   c.skill_name, e.actor, e.detail AS event_detail, rev.detail AS revision_detail,
                   prev.tree AS previous_tree, prev.revision AS previous_revision,
                   CASE WHEN e.revision=c.revision THEN c.base_version END AS current_base_version,
                   CASE WHEN e.revision=c.revision THEN jsonb_build_object(
                        'session_ids',c.detail->'session_ids','experience_batch',c.detail->'experience_batch',
                        'historical_replay',c.detail->'historical_replay') END AS current_sources,
                   CASE WHEN e.revision=c.revision AND rev.detail->>'tree_sha256'=c.tree_sha256
                        THEN c.detail->'bundle_diff' END AS current_diff,
                   CASE WHEN e.revision=c.revision AND rev.detail->>'tree_sha256'=c.tree_sha256
                        THEN jsonb_build_object('rationale',c.detail->'rationale',
                                                 'edit_summary',c.detail->'edit_summary') END AS current_summary,
                   frozen.detail AS frozen_detail, verified.replay AS validation_replay
            FROM page e
            JOIN {self.schema}.skill_candidates c USING (tenant_id, candidate_id)
            LEFT JOIN LATERAL (
                SELECT detail FROM {self.schema}.skill_candidate_events r
                WHERE r.tenant_id=e.tenant_id AND r.candidate_id=e.candidate_id
                  AND r.revision=e.revision AND r.kind IN ('created','revised') ORDER BY seq DESC LIMIT 1
            ) rev ON true
            LEFT JOIN LATERAL (
                SELECT revision,detail->>'tree_sha256' AS tree FROM {self.schema}.skill_candidate_events r
                WHERE r.tenant_id=e.tenant_id AND r.candidate_id=e.candidate_id
                  AND r.revision<e.revision AND r.kind IN ('created','revised') ORDER BY seq DESC LIMIT 1
            ) prev ON true
            LEFT JOIN LATERAL (
                SELECT jsonb_build_object('rationale',v.payload->'detail'->'rationale',
                    'edit_summary',v.payload->'detail'->'edit_summary','base_version',v.payload->'base_version',
                    'session_ids',v.payload->'detail'->'session_ids','bundle_diff',v.payload->'detail'->'bundle_diff',
                    'experience_batch',v.payload->'detail'->'experience_batch') AS detail
                FROM {self.schema}.skill_commands v
                WHERE e.revision <> c.revision AND v.tenant_id=e.tenant_id AND v.kind='skill.validate'
                  AND v.payload->>'candidate_id'=e.candidate_id AND v.payload->>'revision'=e.revision::text
                  AND v.payload->>'tree_sha256'=rev.detail->>'tree_sha256'
                ORDER BY v.created_at, v.command_id LIMIT 1
            ) frozen ON true
            LEFT JOIN LATERAL (
                SELECT v.result->'evaluation'->'replay' AS replay
                FROM {self.schema}.skill_commands v
                WHERE e.kind='verdict' AND e.detail->>'validation_method' IS NULL
                  AND v.tenant_id=e.tenant_id AND v.kind='skill.validate' AND v.finished_at=e.created_at
                  AND v.payload->>'candidate_id'=e.candidate_id AND v.payload->>'revision'=e.revision::text
                  AND v.result->'evaluation'->'replay'->>'verdict'=e.detail->>'verdict'
                ORDER BY v.command_id LIMIT 1
            ) verified ON true
            ORDER BY e.created_at DESC, e.candidate_id, e.seq DESC
            """,
            *args,
        )
        if events:
            total = events[0]["total"]
        elif offset and summary_keys is None:
            total = await conn.fetchval(
                f"SELECT count(*) FROM {self.schema}.skill_candidate_events "
                f"WHERE tenant_id=$1 AND created_at >= $2 AND created_at < $3 AND {event_filter}",
                tenant_id, start, end,
            )
        else:
            total = 0
        items = [_event(row, brief=brief, for_summary=summary_keys is not None) for row in events]
        if brief and summary_keys is None:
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
        return {**counts, "activity_count": total, "events": items}

    async def experience_bodies(self, conn, tenant_id, hashes):
        rows = await conn.fetch(
            f"SELECT sha256, substring(content FOR 7200) AS content FROM {self.schema}.skill_blobs "
            "WHERE tenant_id=$1 AND sha256=ANY($2::text[])",
            tenant_id, hashes,
        )
        return {row["sha256"]: bytes(row["content"]).decode("utf-8", errors="ignore") for row in rows}


def _event(row, *, brief=False, for_summary=False):
    detail = unpack(row["event_detail"])
    output = {k: row[k] for k in ("candidate_id", "seq", "kind", "revision", "created_at", "skill_name")}
    if row["kind"] in ("created", "revised") or brief:
        revision = unpack(row["revision_detail"]) or {}
        frozen = unpack(row["frozen_detail"]) or {}
        current = unpack(row["current_sources"]) or {}
        changes = revision.get("prompt_changes")
        tree = revision.get("tree_sha256", "")
        if changes is None and row["current_diff"] is not None:
            changes = prompt_changes(
                {**unpack(row["current_summary"]), "bundle_diff": unpack(row["current_diff"])}, tree_sha256=tree,
            )
        if changes is None and row["frozen_detail"] is not None:
            changes = prompt_changes(frozen, tree_sha256=tree)
        if brief and row["kind"] != "transition" and revision.get("previous_revision_changes"):
            changes = revision["previous_revision_changes"]
        if for_summary and changes and "brief_evidence" not in changes:
            # Only reuse a fuller archive if it represents the same exact comparison.
            candidates = [frozen]
            if row["current_diff"] is not None:
                candidates.insert(0, {"bundle_diff": unpack(row["current_diff"])})
            for candidate in candidates:
                diff = candidate.get("bundle_diff") or {}
                if diff.get("before_tree_sha256") == changes.get("before_tree_sha256"):
                    richer = prompt_changes(candidate, tree_sha256=tree)
                    if richer:
                        changes = {**changes, "brief_evidence": richer["brief_evidence"]}
                        break
        output["prompt_changes"] = changes if changes is None or for_summary else {
            key: value for key, value in changes.items() if key != "brief_evidence"
        }
        if brief:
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
            previous = row["previous_revision"] if (changes or {}).get("before_tree_sha256") == (
                row["previous_tree"] or ""
            ) else None
            output.update(actor=row["actor"], previous_revision=previous,
                          base_version=revision.get("base_version", frozen.get("base_version")
                                                    or row["current_base_version"]),
                          historical_replay=current.get("historical_replay"), source_ids=sorted(ids))
    if row["kind"] == "verdict":
        replay = unpack(row["validation_replay"]) or {}
        output.update(
            verdict=detail.get("verdict"), validation_method=detail.get("validation_method")
            or replay.get("validation_method"), ab_verdict=detail.get("ab_verdict") or replay.get("ab_verdict"),
        )
    elif row["kind"] == "feedback":
        output.update(kind="validation_blocked", reason=str(detail["validation_acceptance"].get("reason") or "")[:600])
    elif row["kind"] == "transition":
        output.update(kind="published", published_version=detail.get("published_version"))
    return output
