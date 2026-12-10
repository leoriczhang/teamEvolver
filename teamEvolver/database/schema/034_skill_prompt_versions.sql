CREATE TABLE {schema}.skill_prompt_versions (
    tenant_id TEXT NOT NULL REFERENCES {schema}.tenants(tenant_id) ON DELETE CASCADE,
    stage_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version > 0),
    name TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, stage_id, version)
);
ALTER TABLE {schema}.skill_prompt_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.skill_prompt_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON {schema}.skill_prompt_versions
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
