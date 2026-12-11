# TE Management API: Integration to Publication

Follow the operation order, use the inputs from the preceding step, and verify each result. External data sources have a [separate API workflow](../guides/05-datasource-onboarding.md#run-the-workflow-by-api). Custom Agents use [Protocol v2](../agent-integrations/01-protocol-v2.md) to report Sessions, read context and pull Skills.

## Authentication and job receipts

- Use the console login cookie or, for service administration, `Authorization: Bearer <service Root Key>`. Send `X-Tenant-Id: <tenant_id>` on tenant requests. For evolution or workbench requests that select an MA connection, use `X-MA-Connection-Id: <connection_id>`. An existing MA Skill Candidate uses its bound connection.
- Send JSON with `Content-Type: application/json`. On a `409` revision conflict, read the latest content and revision before retrying.
- After `202`, follow the returned `status_url`, usually `GET /api/jobs/{job_id}`. Check `error_code` on `failed`; on `succeeded`, read the feature's result endpoint. Job status shows that execution ended; the result gives the business outcome.
- After signing in to the console, open `/docs` (Swagger UI) or `/redoc` on the same service to browse APIs without selecting a tenant. `GET /openapi.json` returns the deployed OpenAPI schema and also accepts the service Root Key. Calling a tenant endpoint still requires `X-Tenant-Id` and the appropriate permissions. Some endpoints validate JSON directly; use the workflow instructions for those request fields.

Tenant administrators can use `GET /api/operations/task-logs` to query key Worker events in the selected tenant. Filters include the full `task_id`, `level` (`info`, `warning`, or `error`), and `days` (default 1, maximum 14). The page `limit` defaults to 50 and accepts up to 100. The response is `{items, next_cursor}`; pass `next_cursor` as `before_id` for the next page. Logs contain diagnostics without model input or output text.

In Swagger, expand an operation and read **Parameters** for path, query and header inputs, or **Request body → Schema** for JSON fields and required values. For historical Memory replay, take `change_id` from `GET /api/memory/changes` and send `query` and `checklist` in the body. The service reads the before and after snapshots.

## 1. Sign in, select a tenant and test the model

Stage prompts: obtain the stage ID from `GET /api/skill-evolution/prompts`. `GET /api/skill-evolution/prompts/{stage_id}` returns `revision`, `versions` and `active_version` (0 means built-in). PUT to the same path with `expected_revision`: send `prompt` and optional `version_name` to save and activate; send only `version_name` to rename the active custom version; or send `use_version` to activate an existing number without creating a version.

Pass the accepted `job_id` to `GET /api/skill-evolution/jobs/{job_id}/result`. For new evolution jobs, `pinned_prompts` lists version numbers and template SHA-256 hashes at acceptance. It does not imply that every conditional branch ran. Older jobs without snapshots omit the field.

| Operation | API | Input and confirmation |
| --- | --- | --- |
| Check readiness | `GET /readyz` | Expect HTTP 200 and `ready: true`. In production, check the API and Worker separately. |
| Sign in or initialize | `GET /api/auth/status`; `POST /api/auth/login` or `POST /api/auth/bootstrap` | Bootstrap when `needs_setup` is `true`; otherwise sign in. Send `username` and `password` and retain the response cookie. The initial password must be at least 12 characters in PostgreSQL mode. Service operators can use the configured Root Key instead of a cookie for management calls. |
| Select or create a tenant | `GET /api/tenants`; a platform administrator can use `POST /api/tenants` | A create request can use `{"account_id":"demo","display_name":"Example Team"}`. Take `tenant.tenant_id` from the response, or select an existing ID from the list. Get the integration `agent_token` from the create response or `GET /api/tenants/{tenant_id}/token`. |
| Configure the analysis model | `GET /api/model-settings` → `PUT /api/model-settings` | Send the read-back `revision`, `base_url` and `model`, plus `api_key` when adding or replacing a credential. Verify the returned tenant, model and `api_key_present`. |
| Test the model | `POST /api/model-settings/test` | Send `{}` to test the saved configuration. After the job completes, use `GET /api/skill-evolution/jobs/{job_id}/result` and verify `result.ok` is `true` before connecting Sessions. |

## 2. Connect MA and verify Sessions

| Operation | API | Input and confirmation |
| --- | --- | --- |
| Create a connection | `POST /api/ma/connections` | Send `display_name`, `entry_agent_id`, `ma_api_key` and the same tenant's `tenant_token`. Set `provider` to `volcengine-managed-agents` or `byteplus-managed-agents`; optionally set `ma_base_url`, `environment_id` or `replay_enabled`. Keep `connection.connection_id` and wait for the discovery job. |
| Read or update a connection | `GET /api/ma/connections`; `GET /api/ma/connections/{connection_id}`; `PUT /api/ma/connections/{connection_id}` | Check connection and Replay resource status. Use the read-back connection `revision` as `expected_revision` when updating. If the response is `202`, wait for discovery. To rediscover explicitly, use `POST /api/ma/connections/{connection_id}/discover` with no fields. |
| Verify members and Skills | `GET /api/ma/connections/{connection_id}/resources` | Request `kind=agent` and `kind=skill` separately. Compare `record.latest_version` and `record.bound_versions`. |
| Choose the Replay entry model (optional) | `GET /api/ma/connections/{connection_id}/replay-models` | As tenant admin, pick an ID from `models` and PUT `expected_revision` and `replay_model_id` alone to the connection. An empty string restores the source model. |
| Change the members using an existing Skill (optional) | `PUT /api/ma/connections/{connection_id}/resources/{skill_name}/bindings` | Use the Skill resource's `revision` as `expected_revision` and send the full target `agent_ids` list. If a job is returned, wait for it and read back the bound versions. |
| Collect automatically or backfill | `POST /api/ma/connections/{connection_id}/collect` | Automatic collection needs no manual request. To backfill, send `{"session_ids":["native MA Session ID"]}` or time-zone-aware `from_timestamp` / `to_timestamp`. Wait for the collection job. |
| Verify archive and analysis | `GET /api/sessions/page`; `GET /api/sessions/{session_id}/stages`; `GET /api/sessions/{session_id}/content` | Filter the list by `connection_id`, `search` or time and take the TE archive `session_id`. Verify `business_time`, `ingested_at`, the Skill version used and analysis results. A Session can be archived before it qualifies for evolution. |

## 3. Evolve, evaluate and publish

| Operation | API | Input and confirmation |
| --- | --- | --- |
| View workbench statistics and evidence | `GET /api/workbench/statistics`; `GET /api/workbench/statistics/details` | Tenant administrators can filter by `start`, `end` (inclusive Beijing dates), and optional `connection` (MA connection ID). Details use `view` (`sessions`, `usage`, `ranking`, or `outputs`) and its `metric`, with an optional `day` and pagination via `limit` and `offset`. |
| Read and adjust policy | `GET /api/skill-evolution/settings` → `PUT /api/skill-evolution/settings` | Send the `revision` with `evolve` / `validation` changes. `evolve.min_group_sessions` and `evolve.min_group_users` set evidence thresholds; `evolve.evolution_trigger_mode`, `validation.auto_evaluate` and `validation.publish_mode` control separate steps. MA can use `evolve.ma_evidence_ranges`: each entry uses `connection_id`, native `skill_id`, `skill_name` and `min_version` or a time-zone-aware `since`. Supplying both applies their intersection. |
| Preview and start a batch | `GET /api/skill-evolution/preview` → `POST /api/skill-evolution/trigger` | Check `eligible`, `batch`, `remaining` and `active_job_id`. Send `{}` to run one batch under the current policy. For explicit reprocessing only, send `{"session_ids":["TE archive ID"],"reprocess":true}` and optionally `target_skill`. |
| Generate System Prompt suggestions | `POST /api/ma/connections/{connection_id}/prompt-evolution` | Use `{"mode":"evolve"}` or `{}` for Session evidence; `{"mode":"normalize"}` reorganizes the current Prompt without changing behavior. Generation does not publish. |
| Review combined System Prompt edits | `GET /api/ma/connections/{connection_id}/prompt-evolution/workspace` | Read the live `baseline`, grouped `groups` for that baseline, and `publications`. Identical replacements are merged and overlapping changes can be reviewed as alternatives. |
| Publish reviewed System Prompt changes | `POST /api/ma/connections/{connection_id}/prompt-evolution/publish` | Send `base_version`, `base_sha256`, the chosen `selected_changes`, `manual_system` (`null` if unchanged), and the exact `reviewed_system` preview. After the job finishes, verify the new version, publisher and Replay status in `publications`. |
| Read the output | `GET /api/skill-evolution/jobs/{job_id}/result`; `GET /api/skill-candidates` | Read `result.evolutions`. Take `candidate_id` from a `candidate_created` item; read `rationale` for skipped entries. The Candidate list can be filtered by `scope`. |
| Distill experience from older Sessions (optional) | `POST /api/skill-evolution/experience`; `GET /api/skill-evolution/experience` | Send 1–10 archive `session_ids` from the same connection and `target_skill`. MA can also specify `connection_id`. Use the evolution result endpoint to verify the sources and whether a Candidate was created. Use the GET to list recent jobs. |
| Inspect Candidate changes | `GET /api/skill-candidates/{candidate_id}/detail` | Read the evidence, file diff, available `change_groups`, and current `candidate_revision`. |
| Optionally keep only selected changes | `POST /api/skill-candidates/{candidate_id}/changes/preview` → `PUT /api/skill-candidates/{candidate_id}/changes` | Read the IDs to keep from `change_groups`. Preview with `candidate_revision` and `selected_change_ids`. To apply, also send the preview's `bundle_diff.after_tree_sha256` as `preview_tree_sha256`. This returns a new revision of the same Candidate without publishing it. |
| Evaluate the current revision | `POST /api/skill-candidates/{candidate_id}/evaluate` | Send `{"validation_method":"auto"}` or choose `candidate_execution` or `full_ab` explicitly. After the job, read the details again for the Replay verdict. Evaluation does not publish. |
| Publish or reject | `POST /api/skill-candidates/{candidate_id}/validate` or `POST /api/skill-candidates/{candidate_id}/reject` | To publish based on validation, send `{"mode":"auto","candidate_revision":2}`. To confirm manually, send `mode: "confirm"` and the reviewed `candidate_revision`, optionally with `confirmation_reason`. Replace the example revision with your own. Manual confirmation preserves the actual Replay verdict. Reject if the change should not proceed. |
| Verify rollout | Read Candidate details again; for MA also use `GET /api/ma/connections/{connection_id}/releases` and the resource list | Check the origin, validation result, publisher and version. If the result reports a separate `ma.skill` job, read `GET /api/ma/skill-jobs/{job_id}`. For MA, verify each member's bound version. Custom Agents pull and load the version using [`GET /sync/skills`](./04-skill-sync.md). |
| Restore older content (optional) | `GET /api/skills/{name}/versions` → `POST /api/skills/{name}/rollback?target_version=2` | Replace `2` with the target version. If a Candidate is returned, follow the same evaluation, publication and read-back steps. Creating a rollback Candidate leaves the live version unchanged. |

## 4. Datasets and Replay results

| Operation | API | Input and confirmation |
| --- | --- | --- |
| Browse dataset types separately | `GET /api/datasets`; `GET /api/datasets/{dataset_id}` | Filter by `purpose=candidate_source` or `purpose=historical_regression`. TE prepares Candidate-source datasets. Check provenance and missing materials, then validate through the Candidate's `evaluate` endpoint. |
| Create and run historical regression | `POST /api/datasets` → `POST /api/datasets/{dataset_id}/runs` | For example, create with `{"name":"Regression","session_ids":["TE archive ID"]}`. Check that usable cases exist, then send `{}` to run with defaults. Keep the returned `run_id`. |
| Add or export historical cases (optional) | `POST /api/datasets/{dataset_id}/cases`; `GET /api/datasets/{dataset_id}/export` | To add cases, send `session_ids` and optionally the dataset's `expected_revision`. Use the export to inspect cases and their sources. |
| Read regression results | `GET /api/datasets/{dataset_id}/runs/{run_id}`; `GET /api/datasets/{dataset_id}/runs/{run_id}/results/{case_id}` | The first shows the run and case statuses. The second returns an individual result. |
| Try unsaved edits in the workbench | `POST /api/replay-lab/runs` → `GET /api/replay-lab/runs/{run_id}` | Send `skill_id`, `dataset_id` and `candidate_skill_md`. The target Skill must be declared in the dataset. Optionally pin the baseline with `expected_version` / `expected_tree_sha256`. A trial does not publish. |
| Read Candidate Replay history and outputs | `GET /api/replays/skill?candidate_id=...` → `GET /api/replays/{domain}/{run_id}?view=history` | Use `skill` for `domain`. Check sources, Candidate version and Checklist. To download evidence, use its recorded content hash with `GET /api/replay-artifacts/{content_hash}`. |
