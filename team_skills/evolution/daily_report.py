"""Read the daily Skill Evolution activity and the evidence for each revision."""

from __future__ import annotations

from session_ingestion.queries import SessionQueries
from team_skills.candidates.change_evidence import prompt_changes
from team_skills.evolution.repository import unpack


class DailyReportQueries:
    def __init__(self, tx):
        self.schema = tx.pool.schema
        self.sessions = SessionQueries(tx)

    async def read(self, conn, *, tenant_id, start, end, section, limit, offset):
        valuable = await self.sessions.valuable_activity(conn, tenant_id=tenant_id, start=start, end=end)
        consumed = await conn.fetchval(
            f"SELECT count(DISTINCT session_id) FROM {self.schema}.skill_evolution_sessions "
            "WHERE tenant_id=$1 AND consumed_at >= $2 AND consumed_at < $3",
            tenant_id, start, end,
        )
        event_filter = "(kind IN ('created','revised') AND actor='evolution')" if section == "changes" else """(
            kind='verdict'
            OR (kind='transition' AND to_status='published')
            OR (kind='feedback' AND detail ? 'validation_acceptance')
        )"""
        events = await conn.fetch(
            f"""
            WITH page AS (
                SELECT *, count(*) OVER () AS total
                FROM {self.schema}.skill_candidate_events
                WHERE tenant_id=$1 AND created_at >= $2 AND created_at < $3 AND {event_filter}
                ORDER BY created_at DESC, candidate_id, seq DESC LIMIT $4 OFFSET $5
            )
            SELECT e.candidate_id, e.seq, e.kind, e.revision, e.created_at, e.total,
                   c.skill_name, e.detail AS event_detail,
                   CASE WHEN e.kind IN ('created','revised') AND NOT(e.detail ? 'prompt_changes')
                        AND e.revision=c.revision AND e.detail->>'tree_sha256'=c.tree_sha256
                        THEN c.detail->'bundle_diff' END AS current_diff,
                   CASE WHEN e.kind IN ('created','revised') AND NOT(e.detail ? 'prompt_changes')
                        AND e.revision=c.revision AND e.detail->>'tree_sha256'=c.tree_sha256
                        THEN jsonb_build_object('rationale',c.detail->'rationale',
                                                 'edit_summary',c.detail->'edit_summary') END AS current_summary,
                   frozen.detail AS frozen_detail, verified.replay AS validation_replay
            FROM page e
            JOIN {self.schema}.skill_candidates c USING (tenant_id, candidate_id)
            LEFT JOIN LATERAL (
                SELECT jsonb_build_object('rationale', v.payload->'detail'->'rationale',
                                          'edit_summary', v.payload->'detail'->'edit_summary',
                                          'bundle_diff', v.payload->'detail'->'bundle_diff') AS detail
                FROM {self.schema}.skill_commands v
                WHERE e.kind IN ('created','revised') AND NOT(e.detail ? 'prompt_changes')
                  AND e.revision <> c.revision AND v.tenant_id=e.tenant_id AND v.kind='skill.validate'
                  AND v.payload->>'candidate_id'=e.candidate_id AND v.payload->>'revision'=e.revision::text
                  AND v.payload->>'tree_sha256'=e.detail->>'tree_sha256'
                  AND jsonb_typeof(v.payload->'detail'->'bundle_diff'->'files')='array'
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
            tenant_id, start, end, limit, offset,
        )
        if events:
            total = events[0]["total"]
        elif offset:
            total = await conn.fetchval(
                f"SELECT count(*) FROM {self.schema}.skill_candidate_events "
                f"WHERE tenant_id=$1 AND created_at >= $2 AND created_at < $3 AND {event_filter}",
                tenant_id, start, end,
            )
        else:
            total = 0
        return {
            "valuable": valuable, "consumed_sessions": consumed,
            "activity_count": total, "events": [_event(row) for row in events],
        }


def _event(row):
    detail = unpack(row["event_detail"])
    output = {k: row[k] for k in ("candidate_id", "seq", "kind", "revision", "created_at", "skill_name")}
    if row["kind"] in ("created", "revised"):
        changes = detail.get("prompt_changes")
        tree = detail.get("tree_sha256", "")
        if changes is None and row["current_diff"] is not None:
            changes = prompt_changes(
                {**unpack(row["current_summary"]), "bundle_diff": unpack(row["current_diff"])}, tree_sha256=tree,
            )
        if changes is None and row["frozen_detail"] is not None:
            changes = prompt_changes(unpack(row["frozen_detail"]), tree_sha256=tree)
        output["prompt_changes"] = changes
    elif row["kind"] == "verdict":
        replay = unpack(row["validation_replay"]) or {}
        output.update(
            verdict=detail.get("verdict"), validation_method=detail.get("validation_method")
            or replay.get("validation_method"), ab_verdict=detail.get("ab_verdict") or replay.get("ab_verdict"),
        )
    elif row["kind"] == "feedback":
        output.update(kind="validation_blocked", reason=str(detail["validation_acceptance"].get("reason") or "")[:600])
    else:
        output.update(kind="published", published_version=detail.get("published_version"))
    return output
