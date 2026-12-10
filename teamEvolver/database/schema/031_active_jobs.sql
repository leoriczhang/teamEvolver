CREATE INDEX IF NOT EXISTS worker_tasks_active_jobs_idx
    ON {schema}.worker_tasks (tenant_id, (status = 'queued'), created_at DESC, task_id DESC)
    WHERE status NOT IN ('succeeded', 'failed', 'cancelled');
