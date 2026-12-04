-- Keep historical object references readable when duplicate bytes move to CAS.
CREATE TABLE {schema}.storage_object_aliases (
    tenant_id TEXT NOT NULL REFERENCES {schema}.tenants(tenant_id),
    key TEXT NOT NULL,
    target_key TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    size BIGINT NOT NULL CHECK (size >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, key),
    FOREIGN KEY (tenant_id, target_key) REFERENCES {schema}.storage_objects(tenant_id, key),
    CHECK (key <> target_key)
);
ALTER TABLE {schema}.storage_object_aliases ENABLE ROW LEVEL SECURITY;
ALTER TABLE {schema}.storage_object_aliases FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON {schema}.storage_object_aliases
    USING(tenant_id=NULLIF(current_setting('app.tenant_id',true),''))
    WITH CHECK(tenant_id=NULLIF(current_setting('app.tenant_id',true),''));
