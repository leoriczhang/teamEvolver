-- Notifications are hints; claims still read tenant-scoped, durable task rows.
-- Do not send job IDs, clear tenant IDs, or business payloads across LISTEN.
CREATE FUNCTION {schema}.notify_job_ready() RETURNS trigger LANGUAGE plpgsql AS $body$
BEGIN
    IF NEW.status IN ('queued', 'retry_wait') THEN
        PERFORM pg_catalog.pg_notify('te_job_' || pg_catalog.md5(TG_TABLE_SCHEMA),
            pg_catalog.md5(NEW.tenant_id) || ':' || NEW.kind);
    END IF;
    RETURN NULL;
END;
$body$;

CREATE INDEX worker_tasks_lane_ready_idx
    ON {schema}.worker_tasks (tenant_id, kind, available_at, created_at, task_id)
    WHERE status IN ('queued', 'retry_wait');

CREATE INDEX worker_tasks_lane_lease_idx
    ON {schema}.worker_tasks (tenant_id, kind, lease_until)
    WHERE status IN ('running', 'reconciling', 'waiting_external');

CREATE TRIGGER worker_tasks_ready_notice
AFTER INSERT OR UPDATE OF status, available_at ON {schema}.worker_tasks
FOR EACH ROW EXECUTE FUNCTION {schema}.notify_job_ready();

CREATE FUNCTION {schema}.notify_resource_released() RETURNS trigger LANGUAGE plpgsql AS $body$
DECLARE
    job_kind text;
BEGIN
    FOR job_kind IN
        SELECT DISTINCT t.kind FROM {schema}.worker_tasks t
        WHERE t.tenant_id = OLD.tenant_id AND t.exclusive_resource = OLD.resource_key
          AND t.status IN ('queued', 'retry_wait')
    LOOP
        PERFORM pg_catalog.pg_notify('te_job_' || pg_catalog.md5(TG_TABLE_SCHEMA),
            pg_catalog.md5(OLD.tenant_id) || ':' || job_kind);
    END LOOP;
    RETURN NULL;
END;
$body$;

CREATE TRIGGER resource_lease_release_notice
AFTER UPDATE OF lease_until ON {schema}.resource_leases
FOR EACH ROW WHEN (OLD.lease_until IS NOT NULL AND NEW.lease_until IS NULL)
EXECUTE FUNCTION {schema}.notify_resource_released();
