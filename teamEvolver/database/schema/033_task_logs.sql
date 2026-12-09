CREATE TABLE {schema}.task_logs (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES {schema}.tenants(tenant_id) ON DELETE CASCADE,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    task_id TEXT NOT NULL,
    task_kind TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    level TEXT NOT NULL CHECK (level IN ('info', 'warning', 'error')),
    event TEXT NOT NULL,
    details JSONB NOT NULL
);

CREATE INDEX task_logs_recent_idx ON {schema}.task_logs (tenant_id, id DESC);
CREATE INDEX task_logs_task_idx ON {schema}.task_logs (tenant_id, task_id, id DESC);
CREATE INDEX task_logs_retention_idx ON {schema}.task_logs (tenant_id, occurred_at, id);

ALTER TABLE {schema}.task_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.task_logs FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON {schema}.task_logs
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
