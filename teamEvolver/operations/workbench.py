"""Read models for the tenant workbench. Business ledgers remain authoritative."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Shanghai")
BUCKETS = ("both", "skill_only", "experience_only", "neither", "unknown")
SESSION_METRICS = {*BUCKETS, "total", "skill", "experience", "retained", "no_output", "unverified_output"}
USAGE_KINDS = {"skill", "experience"}
OUTPUT_KINDS = {"candidate", "experience", "published"}


def _array(field):
    return f"CASE jsonb_typeof({field}) WHEN 'array' THEN {field} ELSE '[]'::jsonb END"


def _session_read_model(schema):
    return f"""
    WITH archives AS MATERIALIZED (
        SELECT s.session_id,s.business_time,s.ingested_at,s.content_ref,s.content_hash,s.decision,
               'archived'::text AS archive_status,
               s.judge->>'source' AS judge_source,s.filter_audit->>'mode' AS judge_mode,
               coalesce(s.meta->>'title','') AS title,
               coalesce(s.meta->>'ma_parent_session_id','') AS source_id,
               coalesce(s.meta->>'ma_connection_id','') AS connection_id,
               CASE WHEN nullif(s.meta->>'ma_parent_session_id','') IS NOT NULL
                    AND nullif(s.meta->>'ma_connection_id','') IS NOT NULL
                    THEN 'ma:' || (jsonb_build_array(s.meta->>'ma_connection_id',
                                                     s.meta->>'ma_parent_session_id'))::text
                    WHEN coalesce(nullif(s.meta->>'split_from_session',''),
                                  nullif(s.meta->>'session_id',''),nullif(s.external_id,'')) IS NOT NULL
                    THEN 'source:' || jsonb_build_array(s.source,coalesce(i.adapter_id,''),s.user_id,
                        coalesce(nullif(s.meta->>'split_from_session',''),
                                 nullif(s.meta->>'session_id',''),nullif(s.external_id,'')))::text
                    ELSE 'archive:' || s.session_id END AS source_key
        FROM {schema}.sessions s
        LEFT JOIN {schema}.ingestions i ON i.tenant_id=s.tenant_id AND i.ingestion_id=s.ingestion_id
        WHERE s.tenant_id=$1
          AND ($4='' OR s.meta->>'ma_connection_id'=$4)
          AND lower(coalesce(s.meta->>'purpose','')) NOT IN ('replay','evaluation','test','internal_test')
          AND coalesce(s.meta->>'title','') NOT ILIKE 'TE-Replay%'
          AND NOT EXISTS (
              SELECT 1 FROM {schema}.ma_session_cursors m
              WHERE m.tenant_id=s.tenant_id AND m.connection_id=s.meta->>'ma_connection_id'
                AND m.session_id=s.meta->>'ma_parent_session_id' AND m.record->>'purpose'='internal_test'
          )
          AND NOT EXISTS (
              SELECT 1 FROM {schema}.ma_external_effects e
              WHERE e.tenant_id=s.tenant_id AND e.kind='replay-session'
                AND e.connection_id=s.meta->>'ma_connection_id' AND e.remote_id=s.meta->>'ma_parent_session_id'
          )
    ), cursor_rows AS MATERIALIZED (
        SELECT NULL::text AS session_id, nullif(mc.record->>'business_time','')::timestamptz AS business_time,
               NULL::timestamptz AS ingested_at,'' AS content_ref,'' AS content_hash,'' AS decision,
               coalesce(i.status,'collected') AS archive_status,
               NULL::text AS judge_source,NULL::text AS judge_mode,coalesce(mc.record->>'title','') AS title,
               mc.session_id AS source_id,mc.connection_id,
               'ma:' || jsonb_build_array(mc.connection_id,mc.session_id)::text AS source_key
        FROM {schema}.ma_session_cursors mc
        LEFT JOIN {schema}.ingestions i ON i.tenant_id=mc.tenant_id
          AND i.ingestion_id=regexp_replace(mc.record->>'job_id',':session[.]normalize$','')
        WHERE mc.tenant_id=$1 AND ($4='' OR mc.connection_id=$4)
          AND nullif(mc.record->>'business_time','') IS NOT NULL
          AND coalesce(mc.record->>'purpose','') <> 'internal_test'
          AND coalesce(mc.record->>'title','') NOT ILIKE 'TE-Replay%'
          AND NOT EXISTS (
              SELECT 1 FROM {schema}.ma_external_effects e
              WHERE e.tenant_id=mc.tenant_id AND e.kind='replay-session'
                AND e.connection_id=mc.connection_id AND e.remote_id=mc.session_id
          )
    ), source_rows AS MATERIALIZED (
        SELECT * FROM archives UNION ALL SELECT * FROM cursor_rows
    ), first_dates AS MATERIALIZED (
        SELECT source_key,min(business_time) AS started_at,max(ingested_at) AS synchronized_at
        FROM source_rows GROUP BY source_key
    ), scoped AS MATERIALIZED (
        SELECT a.* FROM source_rows a JOIN first_dates f USING (source_key)
        WHERE f.started_at >= $2 AND f.started_at < $3
    ), flow_candidates AS (
        SELECT c.command_id,c.kind,c.created_at,unnest(b.session_ids) AS session_id
        FROM {schema}.skill_commands c JOIN {schema}.skill_evolution_branches b
          USING (tenant_id,command_id)
        WHERE c.tenant_id=$1 AND c.kind='skill.evolve' AND b.branch_key='__inputs__'
        UNION
        SELECT c.command_id,c.kind,c.created_at,source->>'session_id'
        FROM {schema}.skill_commands c
        CROSS JOIN LATERAL jsonb_array_elements(coalesce(c.payload->'sources','[]')) source
        WHERE c.tenant_id=$1 AND c.kind='skill.experience'
        UNION
        SELECT c.command_id,c.kind,c.created_at,ids.value
        FROM {schema}.skill_commands c
        CROSS JOIN LATERAL jsonb_array_elements_text(coalesce(c.payload->'session_ids','[]')) ids
        WHERE c.tenant_id=$1 AND c.kind='skill.evolve' AND NOT EXISTS (
            SELECT 1 FROM {schema}.skill_evolution_branches b
            WHERE b.tenant_id=c.tenant_id AND b.command_id=c.command_id AND b.branch_key='__inputs__'
        )
        UNION
        SELECT c.command_id,c.kind,c.created_at,e.session_id
        FROM {schema}.skill_evolution_sessions e JOIN {schema}.skill_commands c USING (tenant_id,command_id)
        WHERE e.tenant_id=$1 AND c.kind='skill.evolve'
        UNION
        SELECT c.command_id,c.kind,c.created_at,e.session_id
        FROM {schema}.skill_experience_sessions e JOIN {schema}.skill_commands c USING (tenant_id,command_id)
        WHERE e.tenant_id=$1 AND c.kind='skill.experience'
    ), flows AS (
        SELECT DISTINCT ON (s.source_key, f.kind) s.source_key,f.kind,f.command_id,
               coalesce(t.status, CASE WHEN c.finished_at IS NOT NULL THEN 'succeeded' ELSE 'recorded' END) AS status,
               coalesce(c.result->>'status','') AS outcome
        FROM flow_candidates f JOIN scoped s ON s.session_id=f.session_id
        JOIN {schema}.skill_commands c ON c.tenant_id=$1 AND c.command_id=f.command_id
        LEFT JOIN {schema}.worker_tasks t ON t.tenant_id=$1 AND t.task_id=f.command_id
        ORDER BY s.source_key,f.kind,f.created_at DESC,f.command_id DESC
    ), historical_receipts AS MATERIALIZED (
        -- A successful batch is not enough: the receipt must say that it
        -- created or changed a Candidate and identify the incorporated note.
        SELECT b.result->'notes' AS notes,g.result->'experience' AS receipt
        FROM {schema}.skill_evolution_branches b JOIN {schema}.skill_evolution_branches g
          ON g.tenant_id=b.tenant_id AND g.command_id=b.command_id
         AND g.branch_key=substr(b.branch_key,length('__experience__:')+1)
        WHERE b.tenant_id=$1 AND starts_with(b.branch_key,'__experience__:')
          AND g.result#>>'{{experience,status}}' IN ('candidate_created','merged_into_candidate')
        UNION ALL
        SELECT c.result->'notes',c.result FROM {schema}.skill_commands c
        WHERE c.tenant_id=$1 AND c.kind='skill.experience'
          AND c.result->>'status' IN ('candidate_created','merged_into_candidate')
    ), historical_notes AS MATERIALIZED (
        SELECT h.receipt->>'candidate_id' AS candidate_id,
               h.receipt->'incorporated'->>encode(sha256(convert_to(
                   to_json(regexp_replace(n.note->>'markdown','^[[:space:]]+|[[:space:]]+$','','g'))::text,
                   'UTF8')),'hex') AS path,
               n.note->'sources' AS sources
        FROM historical_receipts h
        CROSS JOIN LATERAL jsonb_array_elements({_array('h.notes')}) AS n(note)
        WHERE jsonb_typeof(n.note->'markdown')='string'
    ), historical_refs AS MATERIALIZED (
        SELECT DISTINCT h.candidate_id,h.path,s.session_id
        FROM historical_notes h
        CROSS JOIN LATERAL jsonb_array_elements({_array('h.sources')}) AS ref(source)
        JOIN scoped s ON s.session_id=ref.source->>'session_id'
        WHERE starts_with(h.path,'references/experience/')
    ), historical_candidates AS MATERIALIZED (
        SELECT c.candidate_id,c.detail#>'{{bundle_diff,files}}' AS files,
               c.detail#>'{{experience_batch,sources}}' AS topics
        FROM (SELECT DISTINCT candidate_id FROM historical_refs) r
        JOIN {schema}.skill_candidates c ON c.tenant_id=$1 AND c.candidate_id=r.candidate_id
    ), historical_paths AS MATERIALIZED (
        SELECT c.candidate_id,f.file->>'path' AS path
        FROM historical_candidates c CROSS JOIN LATERAL jsonb_array_elements({_array('c.files')}) AS f(file)
        WHERE f.file->>'status' IN ('added','modified') AND nullif(f.file->>'new_sha256','') IS NOT NULL
          AND f.file->>'new_sha256' IS DISTINCT FROM f.file->>'old_sha256'
    ), historical_sources AS MATERIALIZED (
        SELECT c.candidate_id,t.topic->>'path' AS path,s.source->>'session_id' AS session_id
        FROM historical_candidates c
        CROSS JOIN LATERAL jsonb_array_elements({_array('c.topics')}) AS t(topic)
        CROSS JOIN LATERAL jsonb_array_elements({_array("t.topic->'sources'")}) AS s(source)
    ), historical_evidence AS MATERIALIZED (
        SELECT DISTINCT r.session_id FROM historical_refs r
        JOIN historical_paths p USING (candidate_id,path)
        JOIN historical_sources s USING (candidate_id,path,session_id)
    ), evidence_ids AS MATERIALIZED (
        SELECT unnest(b.session_ids) AS session_id FROM {schema}.skill_evolution_branches b
        WHERE b.tenant_id=$1 AND b.result->>'action'='candidate_created'
        UNION ALL
        SELECT unnest(t.source_session_ids) FROM {schema}.skill_experience_topic_changes t
        WHERE t.tenant_id=$1
        UNION ALL
        SELECT session_id FROM historical_evidence
    ), evidence AS (
        SELECT DISTINCT s.source_key FROM evidence_ids e JOIN scoped s USING (session_id)
    ), latest AS (
        SELECT DISTINCT ON (source_key) * FROM scoped
        ORDER BY source_key,ingested_at DESC NULLS LAST,session_id DESC
    ), reviewed AS (
        SELECT l.*,f.started_at,f.synchronized_at,
               sk.command_id AS skill_job, sk.status AS skill_status, sk.outcome AS skill_outcome,
               ex.command_id AS experience_job, ex.status AS experience_status, ex.outcome AS experience_outcome,
               (ev.source_key IS NOT NULL) AS retained,
               (l.decision='skipped' AND
                NOT (l.content_ref<>'' AND l.content_hash<>'' AND
                     l.judge_source IS NOT DISTINCT FROM 'llm' AND
                     l.judge_mode IS NOT DISTINCT FROM 'merged')) AS excluded_by_filter
        FROM latest l JOIN first_dates f USING (source_key)
        LEFT JOIN flows sk ON sk.source_key=l.source_key AND sk.kind='skill.evolve'
        LEFT JOIN flows ex ON ex.source_key=l.source_key AND ex.kind='skill.experience'
        LEFT JOIN evidence ev ON ev.source_key=l.source_key
    ), classified AS (
        SELECT *, CASE WHEN skill_job IS NOT NULL AND experience_job IS NOT NULL THEN 'both'
            WHEN excluded_by_filter AND skill_job IS NOT NULL THEN 'skill_only'
            WHEN excluded_by_filter AND experience_job IS NOT NULL THEN 'experience_only'
            WHEN excluded_by_filter AND NOT retained THEN 'neither'
            ELSE 'unknown' END AS bucket,
            (NOT retained AND ('succeeded' IN (coalesce(skill_status,''),coalesce(experience_status,'')))
                AND coalesce(skill_status,'') IN ('','succeeded','cancelled')
                AND coalesce(experience_status,'') IN ('','succeeded','cancelled')) AS settled_without_evidence,
            (coalesce(experience_status,'')='succeeded' AND coalesce(experience_outcome,'')='no_new_experience'
                AND coalesce(skill_status,'') IN ('','cancelled')) AS confirmed_no_output,
            (started_at AT TIME ZONE 'Asia/Shanghai')::date AS day
        FROM reviewed
    ), workbench_sessions AS (
        SELECT *, settled_without_evidence AND confirmed_no_output AS no_output,
               settled_without_evidence AND NOT confirmed_no_output AS unverified_output
        FROM classified
    )
    """


def _inside():
    return "($5::date::timestamp AT TIME ZONE 'Asia/Shanghai')"


def _usage_asset(kind):
    # The Skill leaderboard groups display names; experience reads retain their document identity.
    return "u.skill_name" if kind == "skill" else "u.asset_key"


class WorkbenchQueries:
    def __init__(self, conn, schema, tenant_id, start, end, connection_id):
        self.conn, self.schema = conn, schema
        self.params = (tenant_id, start, end, connection_id)

    async def sessions(self):
        return await self.conn.fetch(_session_read_model(self.schema) + """
            SELECT day,bucket,count(*) AS total,count(skill_job) AS skill,
                   count(experience_job) AS experience,count(*) FILTER (WHERE retained) AS retained,
                   count(*) FILTER (WHERE no_output) AS no_output,
                   count(*) FILTER (WHERE unverified_output) AS unverified_output,
                   max(synchronized_at) AS latest_sync
            FROM workbench_sessions GROUP BY day,bucket ORDER BY day
        """, *self.params)

    async def session_details(self, metric, day, limit, offset):
        condition = {
            "total": "true", "skill": "skill_job IS NOT NULL", "experience": "experience_job IS NOT NULL",
            "retained": "retained", "no_output": "no_output", "unverified_output": "unverified_output",
        }.get(metric, "bucket=$8::text")
        return await self.conn.fetch(_session_read_model(self.schema) + f"""
            SELECT session_id,source_id,connection_id,title,started_at,synchronized_at,bucket,
                   archive_status,skill_status,skill_outcome,experience_status,experience_outcome,
                   retained,excluded_by_filter,no_output,unverified_output
            FROM workbench_sessions WHERE ($5::date IS NULL OR day=$5) AND {condition}
            AND $8::text IS NOT NULL
            ORDER BY started_at DESC,session_id LIMIT $6 OFFSET $7
        """, *self.params, day, limit, offset, metric)

    def _usage_scope(self):
        return f"""
            FROM {self.schema}.workbench_usage_events u
            WHERE u.tenant_id=$1 AND u.occurred_at >= $2 AND u.occurred_at < $3
              AND ($4='' OR u.connection_id=$4)
              AND EXISTS (
                  SELECT 1 FROM {self.schema}.sessions archive
                  WHERE archive.tenant_id=u.tenant_id
                    AND archive.meta ? 'ma_parent_session_id'
                    AND archive.meta->>'ma_parent_session_id'=u.source_session_id
                    AND archive.meta->>'ma_connection_id'=u.connection_id
                    AND lower(coalesce(archive.meta->>'purpose','')) NOT IN
                        ('replay','evaluation','test','internal_test')
                    AND coalesce(archive.meta->>'title','') NOT ILIKE 'TE-Replay%'
              )
              AND NOT EXISTS (
                  SELECT 1 FROM {self.schema}.ma_external_effects e WHERE e.tenant_id=u.tenant_id
                    AND e.connection_id=u.connection_id AND e.remote_id=u.source_session_id AND e.kind='replay-session'
              )
              AND NOT EXISTS (
                  SELECT 1 FROM {self.schema}.ma_session_cursors m
                  WHERE m.tenant_id=u.tenant_id AND m.connection_id=u.connection_id
                    AND m.session_id=u.source_session_id AND m.record->>'purpose'='internal_test'
              )
        """

    async def usage(self):
        day = "(u.occurred_at AT TIME ZONE 'Asia/Shanghai')::date"
        return await self.conn.fetch(f"""
            SELECT u.kind,{day} AS day,count(*) AS events,count(DISTINCT u.source_key) AS sessions
            {self._usage_scope()}
            GROUP BY GROUPING SETS ((u.kind,{day}),(u.kind))
        """, *self.params)

    async def ranking(self, kind, day, order, limit, offset):
        sort = "events" if order == "events" else "sessions"
        asset = _usage_asset(kind)
        grouping = asset if kind == "skill" else f"u.connection_id,{asset}"
        return await self.conn.fetch(f"""
            SELECT {asset} AS asset_key,
                   CASE WHEN count(DISTINCT u.connection_id)=1 THEN min(u.connection_id) END AS connection_id,
                   count(DISTINCT u.connection_id) AS source_count,
                   max(u.label) AS label,max(u.skill_name) AS skill_name,
                   count(*) AS events,count(DISTINCT u.source_key) AS sessions
            {self._usage_scope()} AND u.kind=$6
              AND ($5::date IS NULL OR (u.occurred_at >= {_inside()}
                   AND u.occurred_at < {_inside()} + interval '1 day'))
            GROUP BY {grouping} ORDER BY {sort} DESC,asset_key,connection_id LIMIT $7 OFFSET $8
        """, *self.params, day, kind, limit, offset)

    async def usage_details(self, kind, day, asset_key, asset_connection, limit, offset):
        return await self.conn.fetch(f"""
            SELECT u.connection_id,u.label,u.skill_name,u.version,u.occurred_at,u.event_id,u.receipt_id,
                   u.source_session_id,
                   (SELECT a.session_id FROM {self.schema}.sessions a
                    WHERE a.tenant_id=u.tenant_id AND a.meta->>'ma_parent_session_id'=u.source_session_id
                      AND a.meta ? 'ma_parent_session_id'
                      AND a.meta->>'ma_connection_id'=u.connection_id
                    ORDER BY a.ingested_at DESC,a.session_id DESC LIMIT 1) AS session_id
            {self._usage_scope()} AND u.kind=$6 AND ($7='' OR {_usage_asset(kind)}=$7)
              AND ($8='' OR u.connection_id=$8)
              AND ($5::date IS NULL OR (u.occurred_at >= {_inside()}
                   AND u.occurred_at < {_inside()} + interval '1 day'))
            ORDER BY u.occurred_at DESC,u.source_key,u.event_id,u.asset_key LIMIT $9 OFFSET $10
        """, *self.params, day, kind, asset_key, asset_connection, limit, offset)

    async def asset_trend(self, kind, asset_key, asset_connection):
        return await self.conn.fetch(f"""
            SELECT (u.occurred_at AT TIME ZONE 'Asia/Shanghai')::date AS day,
                   count(*) AS events,count(DISTINCT u.source_key) AS sessions
            {self._usage_scope()} AND u.kind=$5 AND {_usage_asset(kind)}=$6 AND ($7='' OR u.connection_id=$7)
            GROUP BY day ORDER BY day
        """, *self.params, kind, asset_key, asset_connection)

    async def sources(self):
        return await self.conn.fetch(f"""
            SELECT m.connection_id,
                   coalesce(r.config->>'display_name','') AS name,m.last_collected_at
            FROM {self.schema}.ma_connections m LEFT JOIN {self.schema}.ma_connection_revisions r
              USING (tenant_id,connection_id,revision)
            WHERE m.tenant_id=$1 ORDER BY m.created_at,m.connection_id
        """, self.params[0])

    async def coverage(self):
        return await self.conn.fetchrow(f"""
            SELECT max(p.indexed_at) AS indexed_at
            FROM {self.schema}.workbench_usage_projection p
            JOIN {self.schema}.sessions s ON s.tenant_id=p.tenant_id AND s.session_id=p.archive_id
             AND s.content_hash=p.content_hash
            WHERE p.tenant_id=$1 AND ($4='' OR s.meta->>'ma_connection_id'=$4)
              AND p.available AND s.business_time < $3 AND s.business_time >= $2
        """, *self.params)

    def _outputs(self):
        return f"""
        WITH assets AS (
            SELECT c.candidate_id,c.skill_name,c.created_at,c.decided_at,c.status,c.published_version
            FROM {self.schema}.skill_candidates c WHERE c.tenant_id=$1
              AND ($4='' OR c.detail#>>'{{baseline_identity,connection_id}}'=$4)
        ), audited_topic_revisions AS MATERIALIZED (
            SELECT e.candidate_id,e.revision,e.created_at AS happened_at,d.changes
            FROM {self.schema}.skill_candidate_events e JOIN assets a USING (candidate_id)
            CROSS JOIN LATERAL (SELECT CASE e.kind
                WHEN 'created' THEN e.detail->'prompt_changes'
                WHEN 'revised' THEN e.detail->'previous_revision_changes'
            END AS changes) d
            WHERE e.tenant_id=$1 AND e.kind IN ('created','revised')
              AND e.created_at >= $2 AND e.created_at < $3 AND e.actor <> 'system:baseline-fusion'
              AND nullif(e.detail->>'tree_sha256','')=d.changes->>'after_tree_sha256'
              AND NOT EXISTS (
                  SELECT 1 FROM {self.schema}.skill_experience_topic_changes t
                  WHERE t.tenant_id=e.tenant_id AND t.candidate_id=e.candidate_id AND t.candidate_revision=e.revision
              )
        ), topic_writes AS (
            SELECT t.candidate_id,t.candidate_revision AS revision,t.path,t.changed_at AS happened_at
            FROM {self.schema}.skill_experience_topic_changes t JOIN assets a USING (candidate_id)
            WHERE t.tenant_id=$1 AND t.changed_at >= $2 AND t.changed_at < $3
            UNION ALL
            SELECT r.candidate_id,r.revision,f.file->>'path',r.happened_at
            FROM audited_topic_revisions r
            CROSS JOIN LATERAL jsonb_array_elements({_array("r.changes->'files'")}) AS f(file)
            WHERE f.file->>'status'='modified' OR (
                f.file->>'status'='added'
                AND jsonb_typeof(r.changes#>'{{brief_evidence,added_experiences}}') IS DISTINCT FROM 'array'
                -- Older audits can prove additions when the preview is complete and no note was moved.
                AND r.changes->>'file_count'=jsonb_array_length({_array("r.changes->'files'")})::text
                AND NOT EXISTS (
                    SELECT 1 FROM jsonb_array_elements({_array("r.changes->'files'")}) AS removed(file)
                    WHERE removed.file->>'status'='deleted'
                      AND lower(removed.file->>'path') LIKE 'references/experience/%.md'
                )
            )
            UNION ALL
            -- The full addition inventory is not limited to the first 20 preview files and excludes renames.
            SELECT r.candidate_id,r.revision,n.note->>'path',r.happened_at
            FROM audited_topic_revisions r
            CROSS JOIN LATERAL jsonb_array_elements(
                {_array("r.changes#>'{brief_evidence,added_experiences}'")}) AS n(note)
            WHERE nullif(n.note->>'sha256','') IS NOT NULL
        ), canonical_topics AS (
            SELECT candidate_id,revision,happened_at,
                   regexp_replace(path,'^references/experience/','references/experience/','i') AS path
            FROM topic_writes WHERE lower(path) LIKE 'references/experience/%.md' AND path LIKE '%.md'
        ), topics AS (
            SELECT DISTINCT ON (a.candidate_id,t.path,(t.happened_at AT TIME ZONE 'Asia/Shanghai')::date)
                   a.candidate_id || ':' || t.revision || ':' || t.path AS asset_id,a.candidate_id,
                   regexp_replace(t.path,'^.*/|[.]md$','','g') AS label,a.skill_name,t.happened_at,t.path
            FROM canonical_topics t JOIN assets a USING (candidate_id)
            ORDER BY a.candidate_id,t.path,(t.happened_at AT TIME ZONE 'Asia/Shanghai')::date,
                     t.happened_at DESC,t.revision DESC
        ), outputs AS (
            SELECT 'candidate' AS kind,candidate_id AS asset_id,candidate_id,skill_name AS label,
                   skill_name,created_at AS happened_at,NULL::integer AS version,NULL::text AS topic_path FROM assets
            UNION ALL
            SELECT 'published',candidate_id,candidate_id,skill_name,skill_name,decided_at,published_version,NULL::text
            FROM assets WHERE status='published'
            UNION ALL
            SELECT 'experience',asset_id,candidate_id,label,skill_name,happened_at,NULL::integer,path FROM topics
        ), dated AS (
            SELECT *, (happened_at AT TIME ZONE 'Asia/Shanghai')::date AS day FROM outputs
            WHERE happened_at >= $2 AND happened_at < $3
        )
        """

    async def outputs(self):
        return await self.conn.fetch(self._outputs() + "SELECT kind,day,count(*) AS total FROM dated GROUP BY kind,day",
                                     *self.params)

    async def output_details(self, kind, day, limit, offset):
        return await self.conn.fetch(self._outputs() + """
            SELECT kind,asset_id,candidate_id,label,skill_name,happened_at,version,topic_path FROM dated
            WHERE kind=$6 AND ($5::date IS NULL OR day=$5)
            ORDER BY happened_at DESC,asset_id LIMIT $7 OFFSET $8
        """, *self.params, day, kind, limit, offset)


async def overview(repo, day_start, day_end):
    sessions = {}
    usage = {}
    outputs = {}
    totals = dict.fromkeys(("total", "skill", "experience", "retained", "no_output", "unverified_output"), 0)
    output_totals = dict.fromkeys(OUTPUT_KINDS, 0)
    empty_outputs = {**output_totals, "experience": None}
    usage_totals = {kind: {"events": None, "sessions": None} for kind in USAGE_KINDS}
    sync = None
    for row in await repo.sessions():
        target = sessions.setdefault(row["day"], {"groups": dict.fromkeys(BUCKETS, 0), **dict.fromkeys(totals, 0)})
        target["groups"][row["bucket"]] = row["total"]
        for key in totals:
            target[key] += row[key]
            totals[key] += row[key]
        if row["latest_sync"] and (sync is None or row["latest_sync"] > sync):
            sync = row["latest_sync"]
    for row in await repo.usage():
        target = usage.setdefault(row["day"], {}) if row["day"] else usage_totals
        target[row["kind"]] = {key: row[key] for key in ("events", "sessions")}
    for row in await repo.outputs():
        outputs.setdefault(row["day"], empty_outputs.copy())[row["kind"]] = row["total"]
        output_totals[row["kind"]] += row["total"]
    days = []
    day = day_start
    while day <= day_end:
        days.append({"day": day, "sessions": sessions.get(day), "usage": usage.get(day, {}),
                     "outputs": outputs.get(day, empty_outputs)})
        day += timedelta(days=1)
    return {
        "days": days, "session_totals": totals, "usage_totals": usage_totals,
        "output_totals": {**output_totals, "experience": output_totals["experience"] or None},
        "sources": [dict(row) for row in await repo.sources()], "latest_sync": sync,
        "usage_indexed_at": (await repo.coverage())["indexed_at"],
        "updated_at": datetime.now(ZONE),
    }
