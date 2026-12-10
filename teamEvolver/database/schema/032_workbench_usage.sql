-- Project auditable MA tool receipts separately from Session and Skill business state.
CREATE TABLE {schema}.workbench_usage_projection (
    tenant_id TEXT NOT NULL REFERENCES {schema}.tenants(tenant_id) ON DELETE CASCADE,
    archive_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    revision INTEGER NOT NULL,
    source_key TEXT NOT NULL,
    available BOOLEAN NOT NULL,
    indexed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, archive_id)
);

CREATE TABLE {schema}.workbench_usage_events (
    tenant_id TEXT NOT NULL REFERENCES {schema}.tenants(tenant_id) ON DELETE CASCADE,
    connection_id TEXT NOT NULL,
    source_key TEXT NOT NULL,
    source_session_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    receipt_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('skill', 'experience')),
    asset_key TEXT NOT NULL,
    skill_name TEXT NOT NULL,
    label TEXT NOT NULL,
    version INTEGER,
    occurred_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (tenant_id, source_key, event_id, kind, asset_key)
);

CREATE INDEX workbench_usage_date_idx
    ON {schema}.workbench_usage_events (tenant_id, occurred_at, connection_id, kind);
CREATE INDEX workbench_source_projection_idx
    ON {schema}.workbench_usage_projection (tenant_id, source_key, indexed_at DESC);
CREATE INDEX workbench_branch_sessions_idx
    ON {schema}.skill_evolution_branches USING gin (session_ids);

CREATE INDEX workbench_ma_archive_idx ON {schema}.sessions
    (tenant_id, (meta->>'ma_connection_id'), (meta->>'ma_parent_session_id'), ingested_at DESC)
    WHERE meta ? 'ma_parent_session_id';

CREATE TABLE {schema}.skill_experience_topic_changes (
    tenant_id TEXT NOT NULL REFERENCES {schema}.tenants(tenant_id) ON DELETE CASCADE,
    candidate_id TEXT NOT NULL,
    candidate_revision INTEGER NOT NULL,
    path TEXT NOT NULL,
    source_session_ids TEXT[] NOT NULL,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, candidate_id, candidate_revision, path),
    FOREIGN KEY (tenant_id, candidate_id) REFERENCES {schema}.skill_candidates(tenant_id, candidate_id) ON DELETE CASCADE
);
CREATE INDEX workbench_topic_changes_idx ON {schema}.skill_experience_topic_changes (tenant_id, changed_at DESC);
CREATE INDEX workbench_topic_sessions_idx ON {schema}.skill_experience_topic_changes USING gin (source_session_ids);

DO $workbench$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'workbench_usage_events', 'workbench_usage_projection', 'skill_experience_topic_changes'
    ] LOOP
        EXECUTE format('ALTER TABLE {schema}.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE {schema}.%I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON {schema}.%I '
            'USING (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), '''')) '
            'WITH CHECK (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), ''''))', t);
    END LOOP;
END
$workbench$;
