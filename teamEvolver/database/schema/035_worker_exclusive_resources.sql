ALTER TABLE {schema}.worker_tasks ADD COLUMN exclusive_resource TEXT NOT NULL DEFAULT '';

-- Apply the claim predicate to work already queued before the new Worker starts.
-- Historical terminal jobs do not need an execution resource.
DO $ddl$
DECLARE
    tenant RECORD;
BEGIN
    FOR tenant IN SELECT tenant_id FROM {schema}.tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.tenant_id, true);
        UPDATE {schema}.worker_tasks
        SET exclusive_resource = 'ma-connection:' || subject_id
        WHERE tenant_id = tenant.tenant_id AND exclusive_resource = ''
          AND status IN ('queued', 'running', 'retry_wait', 'waiting_external', 'reconciling')
          AND subject_type = 'ma_connection'
          AND kind IN ('ma.collect', 'ma.reconcile', 'ma.discover', 'ma.skill', 'ma.prompt_publish');
    END LOOP;
    PERFORM set_config('app.tenant_id', '', true);
END
$ddl$;

CREATE INDEX worker_tasks_ready_resource_idx
    ON {schema}.worker_tasks (tenant_id, exclusive_resource, available_at)
    WHERE exclusive_resource <> '' AND status IN ('queued', 'running', 'retry_wait');
