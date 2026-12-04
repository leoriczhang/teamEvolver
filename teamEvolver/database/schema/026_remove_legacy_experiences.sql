-- Apply only after workers that implement experience.sync have drained.
ALTER TABLE {schema}.worker_tasks NO FORCE ROW LEVEL SECURITY;
DELETE FROM {schema}.worker_tasks WHERE kind = 'experience.sync';
ALTER TABLE {schema}.worker_tasks FORCE ROW LEVEL SECURITY;
ALTER TABLE {schema}.tenant_configs NO FORCE ROW LEVEL SECURITY;
UPDATE {schema}.tenant_configs
SET config = config - 'experience_sync', revision = revision + 1, updated_at = now()
WHERE module = 'skills' AND config ? 'experience_sync';
ALTER TABLE {schema}.tenant_configs FORCE ROW LEVEL SECURITY;
DROP TABLE {schema}.experience_sync_outbox;
DROP TABLE {schema}.experience_commands;
DROP TABLE {schema}.experience_scan_state;
DROP TABLE {schema}.experience_patterns;
DROP TABLE {schema}.experience_pattern_compilations;
DROP TABLE {schema}.experience_occurrences;
DROP TABLE {schema}.skill_experiences;
