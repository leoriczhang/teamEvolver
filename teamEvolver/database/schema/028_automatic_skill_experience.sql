CREATE TABLE {schema}.skill_experience_sessions (
    tenant_id TEXT NOT NULL REFERENCES {schema}.tenants(tenant_id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    command_id TEXT NOT NULL,
    PRIMARY KEY (tenant_id, session_id, content_hash)
);

ALTER TABLE {schema}.skill_experience_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.skill_experience_sessions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON {schema}.skill_experience_sessions
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
