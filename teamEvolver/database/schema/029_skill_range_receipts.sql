-- Keep the original consumption/audit immutable when reconsidering a legacy time-boundary skip.
CREATE TABLE {schema}.skill_range_receipts (
    tenant_id TEXT NOT NULL REFERENCES {schema}.tenants(tenant_id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    connection_id TEXT NOT NULL,
    skill_id TEXT NOT NULL,
    command_id TEXT NOT NULL,
    PRIMARY KEY (tenant_id, session_id, content_hash, connection_id, skill_id)
);
ALTER TABLE {schema}.skill_range_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.skill_range_receipts FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON {schema}.skill_range_receipts
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
