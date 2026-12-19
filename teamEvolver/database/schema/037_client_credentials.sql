CREATE TABLE {schema}.client_credentials (
    tenant_id TEXT NOT NULL REFERENCES {schema}.tenants(tenant_id) ON DELETE CASCADE,
    credential_id TEXT NOT NULL,
    user_id TEXT NOT NULL REFERENCES {schema}.console_users(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (tenant_id, credential_id),
    UNIQUE (tenant_id, token_hash)
);

ALTER TABLE {schema}.client_credentials ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.client_credentials FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON {schema}.client_credentials
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
