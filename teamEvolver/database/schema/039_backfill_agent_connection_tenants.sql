-- Use the same transaction lock as IdentityStore so registrations and
-- membership changes cannot race the attribution of historical rows.
SELECT pg_advisory_xact_lock(
    ('x' || left(encode(sha256(convert_to('{schema}.:console-identity', 'UTF8')), 'hex'), 16))::bit(64)::bigint
);

CREATE FUNCTION pg_temp.agent_connection_epoch(value TEXT) RETURNS NUMERIC
LANGUAGE plpgsql STABLE STRICT AS $$
BEGIN
    -- Legacy registrations recorded UTC timestamps, to the second.
    IF value !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$' THEN
        RETURN NULL;
    END IF;
    RETURN extract(epoch FROM value::timestamptz);
EXCEPTION WHEN invalid_datetime_format OR datetime_field_overflow THEN
    RETURN NULL;
END;
$$;

WITH members AS (
    SELECT user_id, tenant_id,
        CASE WHEN jsonb_typeof(record::jsonb->'created_at') = 'number'
             THEN (record::jsonb->>'created_at')::numeric END AS joined
    FROM {schema}.tenant_memberships
), connections AS (
    SELECT u.id, entry, ord
    FROM {schema}.console_users u
    CROSS JOIN LATERAL jsonb_array_elements(
        CASE WHEN jsonb_typeof(u.record::jsonb->'agent_connections') = 'array'
             THEN u.record::jsonb->'agent_connections' ELSE '[]'::jsonb END
    ) WITH ORDINALITY AS rows(entry, ord)
), inferred AS (
    SELECT c.id, c.ord, owner.tenant_id
    FROM connections c
    CROSS JOIN LATERAL (
        SELECT pg_temp.agent_connection_epoch(c.entry->>'connected_at') AS connected,
               pg_temp.agent_connection_epoch(c.entry->>'last_seen_at') AS last_seen
    ) times
    CROSS JOIN LATERAL (
        SELECT CASE
            -- This is the same sole-membership attribution the old list used.
            WHEN count(*) = 1 THEN min(tenant_id)
            -- Otherwise require one member at connection time and no second
            -- possible member through the end of the last-seen second.
            WHEN times.connected <= times.last_seen
             AND count(*) FILTER (WHERE joined <= times.connected) = 1
             AND count(*) FILTER (WHERE joined IS NULL OR joined < times.last_seen + 1) = 1
            THEN min(tenant_id) FILTER (WHERE joined <= times.connected)
        END AS tenant_id
        FROM members
        WHERE user_id = c.id
    ) owner
    WHERE coalesce(c.entry->>'tenant_id', '') = '' AND coalesce(c.entry->>'runtime', '') <> ''
      AND owner.tenant_id IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM connections scoped
          WHERE scoped.id = c.id AND scoped.entry->>'tenant_id' = owner.tenant_id
            AND scoped.entry->>'runtime' = c.entry->>'runtime'
            AND scoped.entry->>'machine' IS NOT DISTINCT FROM c.entry->>'machine'
      )
), rewritten AS (
    SELECT c.id, jsonb_agg(
        CASE WHEN i.tenant_id IS NULL THEN c.entry
             ELSE c.entry || jsonb_build_object('tenant_id', i.tenant_id) END
        ORDER BY c.ord
    ) AS connections
    FROM connections c
    LEFT JOIN inferred i ON i.id = c.id AND i.ord = c.ord
    GROUP BY c.id
    HAVING count(i.tenant_id) > 0
)
UPDATE {schema}.console_users u
SET record = jsonb_set(u.record::jsonb, ARRAY['agent_connections'], rewritten.connections)::text
FROM rewritten
WHERE u.id = rewritten.id;

DROP FUNCTION pg_temp.agent_connection_epoch(TEXT);
