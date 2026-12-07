# Managed Agents API

For the first evolution, preview the five latest actual versions and Sessions since midnight seven days ago. After confirmation, a tenant administrator can persist `evolve.ma_evidence_ranges` with `PUT /api/skill-evolution/settings` and read it with GET. Pass the current `revision` when replacing the array. Each entry requires `connection_id`, native `skill_id`, `skill_name`, and at least one inclusive lower bound: `min_version` (positive integer) or `since` (timezone-aware ISO timestamp). Both bounds are fixed and combined with AND. Archived valuable Sessions must show actual use; a configured mount is insufficient. Manual and scheduled evolution use the accepted settings snapshot. Saving does not rerun collection or analysis or publish a Skill.

After discovery, collection and synchronization are scheduled independently.
`detail.operation_errors` records each operation's error, Job ID and `retryable`
flag. Success clears only that operation's error. Transient network and upstream
service failures resume at the configured interval even after task retries are
exhausted. Validation failures, authentication failures and version drift pause
automatic scheduling for the affected operation; trigger it manually after repair.
Synchronization failures do not stop Session collection. An unpublished candidate's
target binding is not a deleted Skill; unattached cloud resources retain their
identity. Cloud 404 responses never revive an old TE import.

Entry point: `team_ma/api/__init__.py:create_router`. Console requests require login or a service Root Key and `X-Tenant-Id`. Tenant administrators can write; members read redacted status. Release snapshots accept the current tenant key + `user_id`; connection IDs are not credentials.

## Console Endpoints

| Method | Path | Request and response |
| --- | --- | --- |
| GET | `/api/ma/connections` | `after`, `limit`; returns `connections`, `next_after` |
| GET | `/api/ma/connections/{connection_id}` | Redacted configuration, revision, status, business/pull timestamps and Session cursors |
| POST | `/api/ma/connections` | Configuration and optional `connection_id`; queues discover, 202 + `job_id` / `status_url` |
| PUT | `/api/ma/connections/{connection_id}` | Patch + `expected_revision`; `enabled` pauses / resumes; enabling Replay or changing its dependencies queues discover and returns 202 + Job |
| POST | `/api/ma/connections/{connection_id}/discover` | `{}`, 202 |
| POST | `/api/ma/connections/{connection_id}/collect` | `{session_ids? , from_timestamp? , to_timestamp?}`, 202; timestamps require timezone |
| POST | `/api/ma/connections/{connection_id}/reconcile` | `{}`; observes current cloud Skills, Agents and Environment, reconciles effects and cleans owned resources, 202 |
| POST | `/api/ma/connections/{connection_id}/prompt-evolution` | Administrator requests generation of entry Agent System Prompt edits, `{}`, 202 |
| GET | `/api/ma/connections/{connection_id}/prompt-evolution` | Administrator reads the last 20 runs, their baseline Agent versions, proposed edits and Session evidence |
| GET | `/api/ma/connections/{connection_id}/resources` | `kind=skill|agent`, `after`, `limit`; members, managed versions and tree hashes |
| PUT | `/api/ma/connections/{connection_id}/resources/{skill_name}/bindings` | `{expected_revision, agent_ids}`; existing cloud Skills return 202 + a `ma.skill` Job to bind the latest version and verify readback without a new Skill version; uncreated Skills only save publication targets, using revision zero for new bindings |
| GET | `/api/ma/connections/{connection_id}/releases` | `limit`; complete / partial releases, readback and error facts |
| GET | `/api/ma/skill-jobs/{job_id}` | Actual `ma.skill` status, native write result and error |

Creation and operations support `Idempotency-Key`; reuse with different requests returns 409. Cloud writes, imports, analysis and cleanup run in Workers. Skill queries resolve native metadata and verified snapshots before short business transactions.

New Candidate publication defaults to the selected connection's entry Agent when no explicit targets exist. An explicit empty selection blocks Candidate publication; existing Skills retain their current or explicit associations. Manual cloud resource creation may remain unattached. Results include `deployment_status` (`bound` / `unbound` / `deleted`) and `bound_agents`; attachment requires verified member-reference readback. Unchanged content still verifies and applies bindings without uploading a new version.

The binding endpoint saves `desired_agents` and runs asynchronously. `agents`, `bound_version` and `bound_versions` retain their last observed values until readback succeeds. Clearing all targets detaches the Skill. Failed jobs expose the error without claiming deployment. Binding-only changes do not reset content baselines, historical Evidence or version provenance.

MA Skills use the existing [Skill management endpoints](./09-skills-admin.md) for current contents, native history, edits, creation, files, rollback and deletion. Responses carry `skill_backend: "managed-agents"` and native version numbers. Select a connection with the `connection_id` query parameter; same-name Skills across connections require explicit selection. Writes return `202`, `job_id`, `status_url` and `result_url`; publication requires upload and member-reference readback. Rollback creates a new native version. Unknown uploads reconcile first, and concurrent uploads pause publication. Discovery/reconcile do not pull or push TE library copies.

## Connection Fields

| Field | Meaning |
| --- | --- |
| `provider` | `volcengine-managed-agents` (legacy default) or `byteplus-managed-agents` |
| `display_name`, `entry_agent_id` | Required, 1–200 characters |
| `environment_id` | Optional or empty, at most 200 characters; the Worker observes and updates it from the entry Agent's latest business Session; an explicit value supplies the initial environment when no Session exists |
| `default_user_id` | Optional, at most 200 characters; an explicit default attribution. Empty defaults show an unknown submitter when tags/channel identity are absent |
| `ma_base_url` | Defaults to `https://ark.cn-beijing.volces.com/api/v3` for Volcengine Beijing or `https://ark.ap-southeast.bytepluses.com/api/v3` for BytePlus Singapore. An explicit HTTPS URL takes precedence. |
| `ma_api_key`, `tenant_token` | `ma_api_key` is the Ark key. For a new tenant, a platform administrator calls `POST /api/tenants`: use the returned `tenant.tenant_id` as `X-Tenant-Id` and `agent_token` as `tenant_token`. For an existing tenant, an authorized administrator can reuse `agent_token` from `GET /api/tenants/{tenant_id}/token` when `available` is true. The MA connection stores encrypted credentials and reports only their presence. |
| `ma_secret_ref`, `tenant_token_ref` | Existing refs owned by this tenant; omitted credentials remain unchanged |
| `team_evolver_url` | Compatibility field; native MA Skill management no longer uses TE pull |
| `vault_ids`, `replay_vault_ids` | Business Vaults; Replay freezes source Session references; legacy Replay IDs no longer control new runs |
| `user_tag_prefix` | Default `te-user:` |
| `poll_interval_seconds`, `sync_interval_seconds` | Defaults 60 / 30; range 15–86400 |
| `prompt_evolution_enabled` | Defaults to false. Enables System Prompt candidate generation under the tenant's automatic Skill evolution policy. Skill evolution receives the current entry and binding Agents' Prompts separately from historical Session Prompts |
| `replay_enabled`, `replay_environment_id` | Enabled for new connections; runs freeze the source Session environment, ignoring legacy Replay IDs. Explicit disable and pause remain effective |
| `replay_readonly_mcp` | Exact MCP Server snapshot SHA-256 to verified read-only tool names; applies only with default deny and a matching effective tool allowlist. Changed server configuration or permissions require re-verification |
| `replay_isolation` | `{mcp?}` external tool isolation; legacy `vaults/custom_tools` fields do not replace native references or an executor |
| `runtime_binding` | Optional `{skill_name, paths, working_directory, source?, artifact?, packages?, pre_setup?, replace_setup_script?, bootstrap, ready_file, ready_probe_message?}`; `source` defaults to `embedded`; `skill_mount` verifies pinned Skill files; `openviking` downloads an independent tar.xz pinned by `artifact` (`base_url`, `uri`, `sha256`, `bytes`, `files[{path,sha256,bytes}]`), verifies and caches it before bootstrap; optional `packages.apt/pip` lists merge with source packages for MA provisioning before setup; prerequisites up to 32 KiB; replacing source setup defaults to false; optional read-only probe precedes the business task |

One MA origin + entry Agent can be managed by only one tenant. Revision conflicts and target ownership conflicts return 409. Download, isolation and frozen snapshot gaps fail explicitly; publishing gates are not weakened.

Every proposed Prompt edit cites verifiable excerpts from at least two independent archived Sessions. The original passage must exist in the current baseline and in each cited Session's effective Prompt. Candidates are available for review and are never written back to MA by this operation.

`detail.replay_resources` reports source configuration `status` (`ready/unsupported/disabled`), `environment_id` and `vault_ids`, without secrets. Discovery only reads source resources; it creates no Environment, Vault or credential. Acceptance freezes the actual environment configuration and Vault references from the source Session snapshot. Missing historical snapshots require recollection and Case refresh. Two independent Sessions receive the same input and differ only in the target Skill, with shared TOS output configuration removed. Readback checks Vault references and execution fields. Previously created infrastructure remains historical and is outside new Replay cleanup.

`detail.environment_observation` includes `session_id`, `created_at`, `environment_id` and `environment_hash`. Discovery, collection and synchronization observe the latest business environment by Session creation time. Changes save a connection revision and queue `ma.discover` in one short transaction, preserving the connection, tenant and Key. An absent environment configuration snapshot still permits ID observation, with an empty hash. Without a Session or explicit initial environment, discovery reports retryable `ma_EnvironmentNotObserved`; the scheduler continues retrying at the collection interval.

Not-yet-started discovery/synchronization tasks for a superseded environment return `environment_superseded`, retaining their accepted configuration without replacing the current release. Historical collection retains its original snapshots. Discovery/publication already in progress resumes from its fixed checkpoint.

## Data-Plane Release Snapshot

`GET /sync/ma/{connection_id}?user_id=employee` uses `Authorization: Bearer <tenant-key>`. Responses contain `release_id`, `manifest_hash`, `connection_revision`, entry ID / fixed version, Environment ID / configuration hash, `agents`, `skills` and optional `runtime_tree_sha256`. `environment_alias` is the stable business alias used for lookup, while `environment_name` is the immutable actual MA name. Historical releases can derive the alias from `base_environment` without rewriting existing Environments. Skill `tree_sha256` hashes the canonical file tree and differs from ZIP byte hashes.

Supports `ETag`, `If-None-Match` / 304 and `Cache-Control: private, no-cache`. Only fully applied releases are exposed. Partial synchronization returns the previous complete release; no complete release returns 503. Missing and cross-tenant connections return 404 without leaking resources.

## Replay Configuration

`GET /api/replay/settings` returns `revision` and `config`. `PUT /api/replay/settings` accepts `{expected_revision, config}` with `concurrency` 1–2, `timeout_seconds` 0 (default, no total deadline) or an integer of at least 30 seconds, and `max_interactions` 1–20. Tenant administrator permission is required. MA checks cancellation and ownership throughout execution. Transport and individual operations retain separate timeouts and reconnect handling; elapsed task time alone does not imply failure. Existing positive tenant limits require an explicit update; accepted tasks retain frozen configuration. Entry point: `team_replay/api/settings.py:create_router`.

`GET /api/skill-evolution/settings` and PUT `evolve` support `bundle_text_extensions` to explicitly allow `.mjs/.js/.json` and other text files; static checks remain required. See [MA Integration](../agent-integrations/07-managed-agents.md) for workflows and examples.
