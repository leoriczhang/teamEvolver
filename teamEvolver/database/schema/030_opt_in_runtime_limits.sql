-- Old rows materialized platform defaults with no per-field provenance.
-- Keep values that differ from the old defaults. A legacy value equal to the
-- default cannot be distinguished from a platform-supplied one.
DO $ddl$
DECLARE
    tenant RECORD;
    defaults jsonb := '{"collection_concurrency":1,"ingestion_concurrency":1,
        "analysis_concurrency":2,"evolution_concurrency":1,"experience_concurrency":1,
        "replay_concurrency":1,"background_concurrency":1,"llm_max_concurrency":8,
        "llm_queue_capacity":64}'::jsonb;
    inherited text[];
    legacy_groups jsonb;
BEGIN
    FOR tenant IN SELECT tenant_id FROM {schema}.tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.tenant_id, true);
        SELECT config -> 'evolution_parallel_groups' INTO legacy_groups
          FROM {schema}.tenant_configs
         WHERE tenant_id = tenant.tenant_id AND module = 'skills';
        IF legacy_groups = '4'::jsonb OR jsonb_typeof(legacy_groups) IS DISTINCT FROM 'number'
           OR (legacy_groups #>> '{}') !~ '^[1-9][0-9]*$' THEN
            legacy_groups := NULL;
        END IF;
        SELECT array_agg(entry.key) INTO inherited
          FROM {schema}.tenant_configs AS cfg
          CROSS JOIN LATERAL jsonb_each(cfg.config) AS entry
         WHERE cfg.tenant_id = tenant.tenant_id AND cfg.module = 'runtime'
           AND defaults -> entry.key = entry.value;
        UPDATE {schema}.tenant_configs
           SET config = (config - coalesce(inherited, ARRAY[]::text[])) ||
               CASE WHEN legacy_groups IS NOT NULL AND NOT (config ? 'evolution_parallel_groups')
                    THEN jsonb_build_object('evolution_parallel_groups', legacy_groups)
                    ELSE '{}'::jsonb END,
               revision = revision + 1, updated_at = now()
         WHERE tenant_id = tenant.tenant_id AND module = 'runtime'
           AND (inherited IS NOT NULL OR (legacy_groups IS NOT NULL AND NOT (config ? 'evolution_parallel_groups')));
        SELECT array_agg(entry.key) INTO inherited
          FROM {schema}.tenant_configs AS cfg
          CROSS JOIN LATERAL jsonb_each(cfg.config) AS entry
         WHERE cfg.tenant_id = tenant.tenant_id AND cfg.module = 'skills'
           AND (entry.key = 'evolution_parallel_groups'
                OR (entry.key = 'assessment_timeout_seconds' AND entry.value = '600'::jsonb));
        IF inherited IS NOT NULL THEN
            UPDATE {schema}.tenant_configs
               SET config = config - inherited, revision = revision + 1, updated_at = now()
             WHERE tenant_id = tenant.tenant_id AND module = 'skills';
        END IF;
        UPDATE {schema}.tenant_configs
           SET config = config - 'concurrency', revision = revision + 1, updated_at = now()
         WHERE tenant_id = tenant.tenant_id AND module = 'replay' AND config -> 'concurrency' = '2'::jsonb;
    END LOOP;
    PERFORM set_config('app.tenant_id', '', true);
END
$ddl$;
