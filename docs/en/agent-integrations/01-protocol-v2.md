# Agent Protocol v2

The Agent data plane uses `Authorization: Bearer tevt_...` and a `user_id` declared in the request. The server determines the tenant from the tenant key and the OpenViking Account from the tenant's effective configuration. A caller holding the tenant key can act for any user in that tenant, with no Agent registration or user mapping. Console accounts and Agent integration are independent.

The `te-connect` coding client uses the tenant key. Previously issued `tevc_` client credentials retain their existing permissions and expiry. See [Coding Agent Integration](./04-developer-agents.md).

## Identity

The principal is `(tenant_id, user_id)`. The `user_id` rules are:

- A non-empty string of 1–160 characters after NFKC normalization and trimming.
- Only letters, digits and `_`, `-`, `.`, `@`.
- Not `.` or `..`, and must not contain `..`.

Violations return `400 USER_ID_INVALID`; a missing value returns `400 USER_ID_REQUIRED`. Same-named users in different tenants are isolated. Clients cannot override the tenant or Account; an `X-Tenant-Id` different from the key's tenant returns 403.

## Data Plane

| Endpoint | Identity field | Purpose |
| --- | --- | --- |
| `POST /ingest_session` | Body `runtime_context.user_id` | Report Sessions |
| `GET /internal/agents/context/describe` | Query `user_id` | Context capabilities and scopes |
| `GET /internal/agents/context/skills` | Query `user_id` | Skill list and references |
| `POST /internal/agents/context/resolve`, `read`, `remember`, `forget` | Body `user_id` | Retrieval, reads, personal Memory writes and deletes |
| `POST /internal/agents/context/sessions/start`, `append`, `commit` | Body `user_id` | Context Session |
| `GET /sync/skills` | Query `user_id` | Team Skill bundles |
| `GET /api/session-intake/push-status` | Query `user_id` and `external_id` | Read an ingestion receipt within the current tenant |

`runtime.type` is used for analysis, display and Replay. It is not a credential. Use the tenant key for Agent integration and the applicable administrator permissions for console or operations work.

## Integration order

Get the target tenant key from **Settings → Integration Center → Runtime Push** and choose a stable `user_id`. Send the [minimal request](../api/01-session-ingest.md#minimal-request), then use the Session ID on the same page to verify archival. Add Skill pull, Context, or Replay as needed.

## Schemas

- [Session v2](../../schemas/agent-session-v2.schema.json)
- [Context request v2](../../schemas/agent-context-request-v2.schema.json)
- [Context result v2](../../schemas/agent-context-result-v2.schema.json)
- [Context snapshot v2](../../schemas/agent-context-snapshot-v2.schema.json)

## Boundaries and Constraints

- The Session envelope accepts only `schema_version=teamevolver.agent-session.v2` and `protocol_version=2.0`; `runtime.integration_id` and `runtime_context.external_subject` belong to the retired Agent registration protocol and return 400 when present.
- Custom Agents retrieve team Skills with `GET /sync/skills`.
- Only personal Memory can be written; team Memory, team Skills and team Resources are read-only for Agents.
- Context references expire after 15 minutes and can only be used by the `(tenant_id, user_id)` they were issued to.

See [Session Ingestion](../api/01-session-ingest.md), [Agent Context](../api/02-context-workspace.md), [Skill Pull](../api/04-skill-sync.md) and [Replay Adapter](../api/03-replay-branch.md).
