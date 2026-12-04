CREATE INDEX IF NOT EXISTS skill_candidate_events_day_idx
    ON {schema}.skill_candidate_events (tenant_id, created_at DESC, candidate_id, seq DESC);
CREATE INDEX IF NOT EXISTS skill_evolution_sessions_consumed_at_idx
    ON {schema}.skill_evolution_sessions (tenant_id, consumed_at);
CREATE INDEX IF NOT EXISTS skill_commands_candidate_revision_idx
    ON {schema}.skill_commands (
        tenant_id, (payload->>'candidate_id'), (payload->>'revision'), created_at, command_id
    ) WHERE kind = 'skill.validate';
