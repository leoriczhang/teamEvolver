# Report a Session

Call `POST /ingest_session` after a task ends and authenticate with the current tenant key. The Agent assigns a `session_id` unique within the tenant. Reuse that ID when retrying the same report.

## Minimal request

Each turn may include `models`, an array of model names observed in that turn's
runtime calls. The console lists the models for the conversation and shows
them separately per turn. Omit unknown names; session defaults and analysis
models do not establish which model handled a turn.

```bash
curl --fail-with-body -X POST http://127.0.0.1:52010/ingest_session \
  -H "Authorization: Bearer $TEAMEVOLVER_TENANT_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{
    "schema_version": "teamevolver.agent-session.v2",
    "protocol_version": "2.0",
    "session_id": "task-001",
    "runtime": {"type": "my-agent"},
    "runtime_context": {"user_id": "alice"},
    "turns": [{"turn_num": 1, "prompt_text": "Analyze the costs", "response_text": "The cost report is complete."}]
  }'
```

See the [Session Schema](../../schemas/agent-session-v2.schema.json) for all fields. For evolution, report the actual Session time, full interaction turns, Skills and versions actually used, tool calls and results, and materials and outputs that can be verified.

Coding clients can supply a stable 64-character hexadecimal fingerprint of the original runtime Session as `runtime_context.client_source_id`. Later ranges use different report IDs but share one independent Session identity for evidence thresholds. A tenant key can query `push-status` within its own tenant. User-bound clients can read only their own receipts.

For these clients the report is a transport receipt. TE groups received turns by tenant, user, runtime and source fingerprint, orders them by occurrence and analyzes the conversation under a stable ID. New and late turns refresh its judgment, summary and trace analysis. SOP discovery, experience extraction and Skill evolution use the current analyzed revision, with citations to the original batches. Turns never received are outside this analysis.

Current clients include a `client_turn_id` per native turn and bind the batch ID to its range. `GET /api/sessions/page?grouped=true` pages original conversations before expanding their archive batches. The default API remains archive-based. For coverage, `GET /api/session-intake/push-status` additionally accepts `batch_starts` (up to 40 comma-separated legacy starting IDs), optional `source_id`, and `after_batch` for pagination; `external_id` is the first starting ID. `received` and `archived` contain turn fingerprints, never messages. A local preview is neither a receipt nor an archive.

### context_usage

After reading content through [Agent Context](./02-context-workspace.md), record `context_snapshot_id`, `memory_refs` and `skill_refs` in the turn's `context_usage`. Each reference uses `context_ref` and `operation` (`retrieved`, `injected`, `read` or `selected`). References must belong to the current tenant, user and supplied snapshot.

## Check the result

HTTP `202` includes `ingestion_id`, `job_id` and `status_url` and means the submission was accepted. The `job_id` tracks the first stage. Tenant administrators can check processing status, split results, and archive links in **Integration Center → Runtime Push**, using the original Session ID and user ID. Retrying the same ID returns the existing ingestion record with `dedupe: true`.

The console uses `GET /api/session-intake/push-status?external_id=task-001&user_id=alice`. It returns `items` for an accepted push in the current tenant. A null `session_id` means the item has no archive to open yet. No matching receipt returns `404`.

For `400`, check the protocol, user ID and payload. For `401`, check the tenant key. `413` indicates the body exceeded the limit, 32 MiB by default. See [Protocol v2](../agent-integrations/01-protocol-v2.md#identity) for identity rules.
