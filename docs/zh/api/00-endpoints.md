# 端点索引

本页由 `scripts/docs_endpoint_index.py` 根据 `teamEvolver/app.py:create_app` 组装出的 API 角色路由生成，`tests/contracts/test_docs.py` 校验它与代码一致。不要手工增删行；改路由后重新生成。

认证方式见 [API 概览](./01-overview.md)。所有路由由 API 角色提供；Worker 角色只提供 `/healthz`、`/readyz`、`/status` 和 `/api/logging/status`。


## 健康、状态与日志

详细说明：[07-health-status.md](../api/07-health-status.md)

| Method | Path |
| --- | --- |
| GET | `/api/logging/status` |
| GET | `/healthz` |
| GET | `/readyz` |
| GET | `/status` |

## 统一任务接口

详细说明：[07-health-status.md](../api/07-health-status.md)

| Method | Path |
| --- | --- |
| GET | `/api/jobs/{job_id}` |
| POST | `/api/jobs/{job_id}/cancel` |
| POST | `/api/jobs/{job_id}/retry` |

## 登录、用户、身份与平台设置

详细说明：[20-console-rbac.md](../api/20-console-rbac.md)

| Method | Path |
| --- | --- |
| POST | `/api/auth/bootstrap` |
| POST | `/api/auth/login` |
| POST | `/api/auth/logout` |
| POST | `/api/auth/register` |
| GET | `/api/auth/status` |
| GET | `/api/identity/audit` |
| GET | `/api/identity/tenants` |
| PUT | `/api/identity/users/{user_id}/access` |
| GET | `/api/langfuse-tracing-config` |
| PUT | `/api/langfuse-tracing-config` |
| POST | `/api/langfuse-tracing-config/test` |
| GET | `/api/model-settings` |
| PUT | `/api/model-settings` |
| POST | `/api/model-settings/test` |
| GET | `/api/openviking-accounts` |
| POST | `/api/openviking-accounts/{account}/import-users` |
| GET | `/api/openviking-accounts/{account}/users` |
| GET | `/api/sharing-config` |
| PUT | `/api/sharing-config` |
| POST | `/api/sharing-config/bootstrap-dirs` |
| GET | `/api/skill-publish-requests` |
| POST | `/api/skill-publish-requests/{request_id}/approve` |
| POST | `/api/skill-publish-requests/{request_id}/reject` |
| GET | `/api/storage/status` |
| GET | `/api/team-settings` |
| PUT | `/api/team-settings` |
| GET | `/api/tenants/{tenant_id}/members` |
| PUT | `/api/tenants/{tenant_id}/members/{user_id}` |
| GET | `/api/users` |
| POST | `/api/users` |
| DELETE | `/api/users/{user_id}` |
| GET | `/api/users/{user_id}` |
| PUT | `/api/users/{user_id}/profile` |
| POST | `/api/users/{user_id}/publish-requests` |
| POST | `/api/users/{user_id}/share` |
| GET | `/api/users/{user_id}/skills` |
| POST | `/api/users/{user_id}/skills` |
| DELETE | `/api/users/{user_id}/skills/{name}` |
| GET | `/api/users/{user_id}/skills/{name}` |

## 租户

详细说明：[20-console-rbac.md](../api/20-console-rbac.md)

| Method | Path |
| --- | --- |
| GET | `/api/tenants` |
| POST | `/api/tenants` |
| GET | `/api/tenants/{tenant_id}/config` |
| PUT | `/api/tenants/{tenant_id}/config` |
| POST | `/api/tenants/{tenant_id}/rotate-token` |
| POST | `/api/tenants/{tenant_id}/status` |

## 控制台、平台资产与 Workspace

详细说明：[23-workspace-assets.md](../api/23-workspace-assets.md)

| Method | Path |
| --- | --- |
| GET | `/` |
| DELETE | `/api/openviking/workspace` |
| GET | `/api/openviking/workspace/aggregate` |
| POST | `/api/openviking/workspace/batch-content` |
| POST | `/api/openviking/workspace/cli` |
| GET | `/api/openviking/workspace/config` |
| GET | `/api/openviking/workspace/content` |
| POST | `/api/openviking/workspace/content` |
| GET | `/api/openviking/workspace/level` |
| GET | `/api/openviking/workspace/list` |
| POST | `/api/openviking/workspace/mkdir` |
| GET | `/api/openviking/workspace/tree` |
| GET | `/api/platform-assets/content` |
| GET | `/api/platform-assets/tree` |
| GET | `/console` |

## Agent Context

详细说明：[04-context-workspace.md](../api/04-context-workspace.md)

| Method | Path |
| --- | --- |
| GET | `/internal/agents/context/describe` |
| POST | `/internal/agents/context/forget` |
| POST | `/internal/agents/context/read` |
| POST | `/internal/agents/context/remember` |
| POST | `/internal/agents/context/resolve` |
| POST | `/internal/agents/context/sessions/append` |
| POST | `/internal/agents/context/sessions/commit` |
| POST | `/internal/agents/context/sessions/start` |
| GET | `/internal/agents/context/skills` |

## Session 接入与数据源

详细说明：[03-session-ingest.md](../api/03-session-ingest.md)

| Method | Path |
| --- | --- |
| GET | `/api/datasource` |
| PUT | `/api/datasource` |
| GET | `/api/datasource/code` |
| PUT | `/api/datasource/code` |
| POST | `/api/datasource/code/test` |
| GET | `/api/datasource/connections` |
| GET | `/api/datasource/connections/{identity}` |
| PUT | `/api/datasource/connections/{identity}` |
| POST | `/api/datasource/connections/{identity}/pull` |
| POST | `/api/datasource/connections/{identity}/sessions` |
| POST | `/api/datasource/connections/{identity}/test` |
| GET | `/api/datasource/jobs/{job_id}/progress` |
| GET | `/api/datasource/jobs/{job_id}/result` |
| POST | `/api/datasource/pull` |
| GET | `/api/datasource/schedule` |
| PUT | `/api/datasource/schedule` |
| POST | `/api/datasource/schedule/run` |
| POST | `/api/datasource/sessions` |
| POST | `/api/datasource/test` |
| GET | `/api/ingestions/{ingestion_id}` |
| GET | `/api/sessions` |
| GET | `/api/sessions/analysis` |
| GET | `/api/sessions/export` |
| GET | `/api/sessions/page` |
| GET | `/api/sessions/{session_id}` |
| GET | `/api/sessions/{session_id}/content` |
| GET | `/api/sessions/{session_id}/stages` |
| POST | `/ingest_session` |

## Skill、候选、经验、导入导出与工作台

详细说明：[09-skills-admin.md](../api/09-skills-admin.md)

| Method | Path |
| --- | --- |
| POST | `/api/experience-sync/import` |
| GET | `/api/experience-sync/jobs/{job_id}/result` |
| GET | `/api/experience-sync/status` |
| POST | `/api/experience-sync/trigger` |
| GET | `/api/replay-lab/datasets` |
| POST | `/api/replay-lab/datasets` |
| POST | `/api/replay-lab/datasets/synthesize` |
| DELETE | `/api/replay-lab/datasets/{dataset_id}` |
| POST | `/api/replay-lab/datasets/{dataset_id}/clone` |
| GET | `/api/replay-lab/jobs/{job_id}/result` |
| GET | `/api/replay-lab/runs` |
| POST | `/api/replay-lab/runs` |
| GET | `/api/replay-lab/runs/{run_id}` |
| GET | `/api/replay-lab/skills` |
| GET | `/api/replay-lab/skills/{name}` |
| POST | `/api/replay-lab/skills/{name}/save` |
| GET | `/api/replay-lab/workspace` |
| GET | `/api/replay-lab/workspace/{name}/file` |
| PUT | `/api/replay-lab/workspace/{name}/file` |
| GET | `/api/skill-candidates` |
| PUT | `/api/skill-candidates/{candidate_id}/content` |
| GET | `/api/skill-candidates/{candidate_id}/detail` |
| POST | `/api/skill-candidates/{candidate_id}/evaluate` |
| PUT | `/api/skill-candidates/{candidate_id}/execution-content` |
| PATCH | `/api/skill-candidates/{candidate_id}/feedback` |
| POST | `/api/skill-candidates/{candidate_id}/independent-validation` |
| POST | `/api/skill-candidates/{candidate_id}/reject` |
| POST | `/api/skill-candidates/{candidate_id}/resume-after-rollback` |
| POST | `/api/skill-candidates/{candidate_id}/validate` |
| POST | `/api/skill-candidates/{candidate_id}/validation-budget` |
| GET | `/api/skill-evolution/execution-profiles` |
| POST | `/api/skill-evolution/execution-profiles` |
| POST | `/api/skill-evolution/execution-profiles/preview` |
| GET | `/api/skill-evolution/execution-profiles/{profile_id}` |
| GET | `/api/skill-evolution/execution-profiles/{profile_id}/evaluation` |
| PUT | `/api/skill-evolution/execution-profiles/{profile_id}/evaluation` |
| GET | `/api/skill-evolution/execution-profiles/{profile_id}/integration` |
| GET | `/api/skill-evolution/execution-profiles/{profile_id}/releases/{release_id}` |
| POST | `/api/skill-evolution/execution-profiles/{profile_id}/rollback` |
| GET | `/api/skill-evolution/execution-profiles/{profile_id}/session-match` |
| POST | `/api/skill-evolution/execution-profiles/{profile_id}/variable-contexts` |
| POST | `/api/skill-evolution/execution-profiles/{profile_id}/variable-contexts/preview` |
| GET | `/api/skill-evolution/jobs/{job_id}/result` |
| GET | `/api/skill-evolution/pipeline` |
| GET | `/api/skill-evolution/prompts` |
| GET | `/api/skill-evolution/prompts/{stage_id}` |
| PUT | `/api/skill-evolution/prompts/{stage_id}` |
| POST | `/api/skill-evolution/prompts/{stage_id}/reset` |
| POST | `/api/skill-evolution/prompts/{stage_id}/test` |
| GET | `/api/skill-evolution/session-samples` |
| GET | `/api/skill-evolution/settings` |
| PUT | `/api/skill-evolution/settings` |
| POST | `/api/skill-evolution/trigger` |
| GET | `/api/skill-experience-patterns` |
| POST | `/api/skill-experience-patterns/compile` |
| GET | `/api/skill-experiences` |
| GET | `/api/skills` |
| POST | `/api/skills` |
| POST | `/api/skills/export` |
| POST | `/api/skills/import` |
| GET | `/api/skills/transfer/channels` |
| GET | `/api/skills/transfer/jobs/{job_id}/download` |
| GET | `/api/skills/transfer/jobs/{job_id}/result` |
| GET | `/api/skills/transfer/skills` |
| DELETE | `/api/skills/{name}` |
| GET | `/api/skills/{name}` |
| POST | `/api/skills/{name}/files` |
| DELETE | `/api/skills/{name}/files/{rel_path:path}` |
| POST | `/api/skills/{name}/rollback` |
| GET | `/api/skills/{name}/versions` |
| GET | `/api/skills/{name}/versions/{version}` |
| GET | `/history` |
| GET | `/sync/skills` |
| POST | `/sync/skills/execution-receipt` |

## Replay、数据集与 Replay Adapter

详细说明：[05-replay-branch.md](../api/05-replay-branch.md)

| Method | Path |
| --- | --- |
| GET | `/api/datasets` |
| POST | `/api/datasets` |
| DELETE | `/api/datasets/{dataset_id}` |
| GET | `/api/datasets/{dataset_id}` |
| PATCH | `/api/datasets/{dataset_id}` |
| POST | `/api/datasets/{dataset_id}/cases` |
| DELETE | `/api/datasets/{dataset_id}/cases/{case_id}` |
| GET | `/api/datasets/{dataset_id}/cases/{case_id}` |
| PATCH | `/api/datasets/{dataset_id}/cases/{case_id}` |
| GET | `/api/datasets/{dataset_id}/export` |
| GET | `/api/datasets/{dataset_id}/runs` |
| POST | `/api/datasets/{dataset_id}/runs` |
| GET | `/api/datasets/{dataset_id}/runs/{run_id}` |
| POST | `/api/datasets/{dataset_id}/runs/{run_id}/cancel` |
| GET | `/api/datasets/{dataset_id}/runs/{run_id}/cases/{case_id}` |
| GET | `/api/datasets/{dataset_id}/runs/{run_id}/results/{case_id}` |
| GET | `/api/replay-adapter` |
| PUT | `/api/replay-adapter` |
| GET | `/api/replay-adapter/code` |
| PUT | `/api/replay-adapter/code` |
| POST | `/api/replay-adapter/code/test` |
| GET | `/api/replay-evaluation` |
| PUT | `/api/replay-evaluation` |
| GET | `/api/replay-evaluator-adapter` |
| GET | `/api/replay-evaluator-adapter/code` |
| PUT | `/api/replay-evaluator-adapter/code` |
| GET | `/api/replay-evaluator-adapter/example` |
| POST | `/api/replays/{domain}` |
| GET | `/api/replays/{domain}/{run_id}` |
| GET | `/api/replays/{domain}/{run_id}/input` |

## 团队 Memory

详细说明：[11-team-memory-aggregation.md](../api/11-team-memory-aggregation.md)

| Method | Path |
| --- | --- |
| GET | `/api/aggregation/okf-skill` |
| PUT | `/api/aggregation/okf-skill` |
| POST | `/api/aggregation/run` |
| GET | `/api/aggregation/runs` |
| GET | `/api/aggregation/settings` |
| POST | `/api/aggregation/settings` |
| GET | `/api/aggregation/status/{task_id}` |
| POST | `/api/aggregation/users` |
| GET | `/api/memory/changes` |
| POST | `/api/memory/changes/{change_id}/true-replay` |
| GET | `/api/memory/changes/{change_id}/true-replays` |
| GET | `/api/memory/maintenance/dry-run` |
| POST | `/api/memory/maintenance/run` |
| GET | `/api/memory/maintenance/status` |
| POST | `/api/openviking/memory/true-replay` |

## 知识库挖掘

详细说明：[22-knowledge-mining.md](../api/22-knowledge-mining.md)

| Method | Path |
| --- | --- |
| GET | `/api/knowledge-mining/capabilities` |
| GET | `/api/knowledge-mining/config` |
| GET | `/api/knowledge-mining/content` |
| POST | `/api/knowledge-mining/content` |
| DELETE | `/api/knowledge-mining/entry` |
| POST | `/api/knowledge-mining/graph` |
| GET | `/api/knowledge-mining/jobs/{job_id}/result` |
| GET | `/api/knowledge-mining/tasks` |
| POST | `/api/knowledge-mining/tasks` |
| GET | `/api/knowledge-mining/tasks/{identifier}` |
| POST | `/api/knowledge-mining/tasks/{identifier}/cancel` |
| GET | `/api/knowledge-mining/tree` |
| POST | `/api/knowledge-mining/upload` |
| GET | `/api/knowledge-mining/wiki-roots` |

## Skill 挖掘

详细说明：[17-skill-mining.md](../api/17-skill-mining.md)

| Method | Path |
| --- | --- |
| GET | `/api/mined-jobs/{identifier}` |
| POST | `/api/mined-jobs/{job_id}/skills/{skill_name}/submit` |
| GET | `/api/mining/artifacts/content` |
| POST | `/api/mining/artifacts/content` |
| GET | `/api/mining/config` |
| POST | `/api/mining/dialogue-datasets` |
| GET | `/api/mining/input-sources` |
| GET | `/api/mining/input-sources/{source_id}` |
| GET | `/api/mining/jobs` |
| POST | `/api/mining/jobs` |
| DELETE | `/api/mining/jobs/{job_id}` |
| GET | `/api/mining/jobs/{job_id}` |
| POST | `/api/mining/jobs/{job_id}/continue` |
| POST | `/api/mining/jobs/{job_id}/finish` |
| POST | `/api/mining/jobs/{job_id}/resume` |
| POST | `/api/mining/jobs/{job_id}/stop` |
| POST | `/api/mining/jobs/{job_id}/supplements` |
| DELETE | `/api/mining/ov-entry` |
| GET | `/api/mining/ov-source-content` |
| POST | `/api/mining/ov-source-content` |
| GET | `/api/mining/ov-source-tree` |
| POST | `/api/mining/ov-source-upload` |
| GET | `/api/mining/ov-sources` |
| POST | `/api/mining/ov-sources` |
| DELETE | `/api/mining/ov-sources/{source_id}` |
| PATCH | `/api/mining/ov-sources/{source_id}` |
| GET | `/api/mining/ov-tree` |
| POST | `/api/mining/prompts/{stage_id}/reset` |
| GET | `/api/mining/settings` |
| POST | `/api/mining/settings` |

共 267
