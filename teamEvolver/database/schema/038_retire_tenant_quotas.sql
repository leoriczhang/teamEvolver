UPDATE {schema}.tenants
SET config = config - 'max_concurrent_sessions' - 'max_evolve_per_day'
WHERE config ?| ARRAY['max_concurrent_sessions', 'max_evolve_per_day'];
