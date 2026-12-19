# TE 管理 API：从接入到发布

按操作顺序列出管理端调用、参数来源和完成标志。外部数据源有单独的 [API 操作表](../guides/05-datasource-onboarding.md#按-api-操作)；自有 Agent 通过 [协议 v2](../agent-integrations/01-protocol-v2.md) 上报、读取上下文和拉取 Skill。

编程 Agent 复用租户 Key 接入；登录控制台后可通过 `GET /api/client-credentials/skill-package` 下载不含部署信息的通用 Skill。

## 认证和任务回执

- 管理端使用控制台登录 Cookie，或由运维用 `Authorization: Bearer <服务 Root Key>`。租户操作带 `X-Tenant-Id: <tenant_id>`；需要显式选择 MA 连接的进化和工作台调用可带 `X-MA-Connection-Id: <connection_id>`。现有 MA Skill 候选以它所绑定的连接为准。
- 写 JSON 时用 `Content-Type: application/json`。遇到 `409` 版本冲突时先读取最新内容和 revision，再决定是否重试。
- 收到 `202` 后按返回的 `status_url` 查询，通常是 `GET /api/jobs/{job_id}`。`failed` 时看 `error_code`；`succeeded` 后再查对应结果接口。任务状态表示执行已结束，业务结论要看结果。
- 登录控制台后，在同一服务地址打开 `/docs`（Swagger UI）或 `/redoc` 即可浏览接口，无需选择租户。`GET /openapi.json` 提供当前部署版本的 OpenAPI 定义，也支持服务 Root Key。实际调用租户接口仍须传 `X-Tenant-Id` 并具备相应权限；部分接口直接校验 JSON，请求字段以对应操作说明为准。

租户管理员可用 `GET /api/operations/task-logs` 查询当前租户的关键 Worker 日志。支持完整 `task_id`、`level`（`info` / `warning` / `error`）、最近 `days` 天（默认 1，最多 14）和每页 `limit`（默认 50，最多 100）。响应为 `{items, next_cursor}`，下一页用 `before_id` 传入 `next_cursor`。记录为结构化诊断信息，不含模型输入或输出正文。

在 Swagger 中展开接口：**Parameters** 说明路径、查询参数及请求头的用途，**Request body → Schema** 说明 JSON 字段和必填项。例如，回放历史 Memory 变更时，路径里的 `change_id` 来自 `GET /api/memory/changes`；请求体传 `query` 和 `checklist`，服务自动读取变更前后的正文。

开发客户端凭证由本人控制台登录后通过 `GET /api/client-credentials` 查询、`POST /api/client-credentials` 登记（`label`、`token_hash`、可选 `days`）或通过 `DELETE /api/client-credentials/{credential_id}` 撤销。原始客户端 Token 只保存在客户端。该凭证不能代替管理登录。

## 1. 登录、选择租户和测试模型

阶段 Prompt：从 `GET /api/skill-evolution/prompts` 取阶段 ID，再用 `GET /api/skill-evolution/prompts/{stage_id}` 读取 `revision`、`versions` 和 `active_version`（0 表示内置默认）。向同一路径 PUT，带 `expected_revision`：提交 `prompt` 与可选 `version_name` 保存并生效，仅传 `version_name` 重命名当前自定义版，仅传 `use_version` 切换到指定编号。切换不创建新版本。

用受理返回的 `job_id` 查询 `GET /api/skill-evolution/jobs/{job_id}/result`。新进化任务的 `pinned_prompts` 按阶段列出受理时固定的编号和模板 SHA-256；这份清单不表示每个条件分支都已执行。旧任务没有快照时不补猜。

| 操作 | API | 输入和验收 |
| --- | --- | --- |
| 确认服务就绪 | `GET /readyz` | HTTP 200 且 `ready: true`。生产环境分别检查 API 和 Worker。 |
| 登录或首次初始化 | `GET /api/auth/status`；`POST /api/auth/login` 或 `POST /api/auth/bootstrap` | `needs_setup` 为 `true` 时走初始化，否则登录。请求传 `username`、`password`；保留响应 Cookie。PostgreSQL 模式下初始化密码至少 12 个字符。运维可用已配置的服务 Root Key 代替 Cookie 调管理 API。 |
| 选择或创建租户 | `GET /api/tenants`；平台管理员可用 `POST /api/tenants` | 新建可传 `{"account_id":"demo","display_name":"示例团队"}`，取 `tenant.tenant_id`；已有租户用列表中的 ID。接入所需的 `agent_token` 可从创建响应或 `GET /api/tenants/{tenant_id}/token` 获取。 |
| 配置分析模型 | `GET /api/model-settings` → `PUT /api/model-settings` | 保存时传读到的 `revision`、`base_url`、`model`，新增或替换凭证时传 `api_key`。核对返回的租户、模型和 `api_key_present`。 |
| 实际测试模型 | `POST /api/model-settings/test` | 传 `{}` 测试已保存配置。先等任务完成，再用 `GET /api/skill-evolution/jobs/{job_id}/result` 确认 `result.ok` 为 `true`，然后接入会话。 |

## 2. 接入 MA 并确认会话可用

| 操作 | API | 输入和验收 |
| --- | --- | --- |
| 新建连接 | `POST /api/ma/connections` | 填 `display_name`、`entry_agent_id`、`ma_api_key` 和同租户的 `tenant_token`。`provider` 用 `volcengine-managed-agents` 或 `byteplus-managed-agents`；可配 `ma_base_url`、`environment_id`、`replay_enabled`。取 `connection.connection_id`，等自动提交的发现任务完成。 |
| 读取或更新连接 | `GET /api/ma/connections`；`GET /api/ma/connections/{connection_id}`；`PUT /api/ma/connections/{connection_id}` | 确认连接和回放资源状态。更新时以刚读到的连接 `revision` 作 `expected_revision`；返回 `202` 时等待重新发现。也可用 `POST /api/ma/connections/{connection_id}/discover`（无字段）重做发现。 |
| 核对成员和 Skill | `GET /api/ma/connections/{connection_id}/resources` | 分别传 `kind=agent` 和 `kind=skill`；比较 `record.latest_version` 和 `record.bound_versions`。 |
| 选择回放入口模型（可选） | `GET /api/ma/connections/{connection_id}/replay-models` | 管理员从 `models` 选 ID，单独 PUT 到连接，提交 `expected_revision` 和 `replay_model_id`；空字符串恢复来源模型。 |
| 调整已有 Skill 的成员挂载（可选） | `PUT /api/ma/connections/{connection_id}/resources/{skill_name}/bindings` | 用 Skill 资源项的 `revision` 作 `expected_revision`，传完整目标 `agent_ids`。如返回后台任务，完成后回读各成员绑定版本。 |
| 自动采集或补采 | `POST /api/ma/connections/{connection_id}/collect` | 自动采集无需手动调用。补采可传 `{"session_ids":["原生MA会话ID"]}`，或提交带时区的 `from_timestamp` / `to_timestamp`。等采集任务完成。 |
| 核对正式归档 | `GET /api/sessions/page`；`GET /api/sessions/{session_id}/stages`；`GET /api/sessions/{session_id}/content` | 列表可按 `connection_id`、`search` 或时间查询，取 TE 归档 `session_id`。详情核对 `business_time`、`ingested_at`、实际 Skill 版本和分析结果。接入与归档成功不代表该会话已进入进化。 |

## 3. 进化、评估和发布

| 操作 | API | 输入和验收 |
| --- | --- | --- |
| 查看工作台统计和证据 | `GET /api/workbench/statistics`；`GET /api/workbench/statistics/details` | 租户管理员用 `start`、`end`（含端点的北京时间日期）及可选的 `connection`（MA 连接 ID）筛选。明细用 `view`（`sessions`、`usage`、`ranking`、`outputs`）和相应 `metric`，可用 `day` 查看单日，用 `limit` 和 `offset` 分页。 |
| 查看和调整策略 | `GET /api/skill-evolution/settings` → `PUT /api/skill-evolution/settings` | 写入带 `revision` 的 `evolve` / `validation` 改动。`evolve.min_group_sessions`、`evolve.min_group_users` 是门槛；`evolve.evolution_trigger_mode`、`validation.auto_evaluate`、`validation.publish_mode` 分别决定触发、评估和发布。MA 可配置 `evolve.ma_evidence_ranges`，每项用 `connection_id`、原生 `skill_id`、`skill_name`，加 `min_version` 或带时区的 `since`，两者同时提供时取交集。 |
| 预览并开始一轮 | `GET /api/skill-evolution/preview` → `POST /api/skill-evolution/trigger` | 看 `eligible`、`batch`、`remaining`、`active_job_id`；传 `{}` 按当前策略跑一轮。明确重处理历史归档时才传 `{"session_ids":["TE归档ID"],"reprocess":true}`，必要时加 `target_skill`。 |
| 生成 System Prompt 建议 | `POST /api/ma/connections/{connection_id}/prompt-evolution` | `{"mode":"evolve"}` 或 `{}` 从会话找职责缺口；`{"mode":"normalize"}` 整理正文且保留原有行为。生成不会发布。 |
| 审阅 System Prompt 合并候选 | `GET /api/ma/connections/{connection_id}/prompt-evolution/workspace` | 获取实时 `baseline`、同一基线的 `groups` 和 `publications`。完全相同的替换合并，修改同一段的替换展开供选择。 |
| 统一发布 System Prompt | `POST /api/ma/connections/{connection_id}/prompt-evolution/publish` | 传 `base_version`、`base_sha256`、选中的 `selected_changes`、手动正文 `manual_system`（没手动改则传 `null`）及最终预览 `reviewed_system`。等待后台任务完成后，从工作区 `publications` 核对新版、发布人和回放状态。 |
| 查看本轮产出 | `GET /api/skill-evolution/jobs/{job_id}/result`；`GET /api/skill-candidates` | 看 `result.evolutions`；从 `candidate_created` 项取 `candidate_id`，跳过项查 `rationale`。候选列表可按 `scope` 查询。 |
| 从历史会话提炼经验（可选） | `POST /api/skill-evolution/experience`；`GET /api/skill-evolution/experience` | 提交同一连接的 1–10 个归档 `session_ids` 和 `target_skill`；MA 也可显式传 `connection_id`。用通用进化结果接口查看来源和是否生成候选；GET 可查近期任务。 |
| 查候选差异 | `GET /api/skill-candidates/{candidate_id}/detail` | 查证据、文件差异、可选改动组 `change_groups` 和当前 `candidate_revision`。 |
| 从驳回反馈迭代进化黑名单 | `POST /api/skill-evolution/blacklist/draft`；`PUT /api/skill-evolution/prompts/evolution_blacklist` | 用当前配置的 `expected_revision` 请求草稿，再读取任务结果。草稿不改变当前版本。审阅后可保存或切换提示词版本。通过设置中的 `evolve.evolution_blacklist_enabled` 控制是否为新任务注入，默认关闭。任务结果的 `evolution_blacklist` 可核对固定版本。 |
| 预览小批验收 | `GET /api/skill-candidates/release-batch?candidate_id=…&candidate_id=…` | 每批最多五个待审 MA 候选，各取一个真实来源数据集和一个独立历史回归数据集。预览列出固定修订和缺口，不启动回放或发布。 |
| 执行小批验收 | `POST /api/skill-candidates/release-batch` | 传 `candidate_ids` 数组、预览的 `plan_hash` 和 MA 连接。清单齐全且未变才整批入队，每个候选固定执行所选的两个用例；仅评估。 |
| 可选：只采纳部分改动 | `POST /api/skill-candidates/{candidate_id}/changes/preview` → `PUT /api/skill-candidates/{candidate_id}/changes` | 从 `change_groups` 取要保留的 ID。预览传 `candidate_revision` 和 `selected_change_ids`；应用时再传预览返回的 `bundle_diff.after_tree_sha256` 作为 `preview_tree_sha256`。返回同一个候选的新修订，不发布。 |
| 评估当前修订 | `POST /api/skill-candidates/{candidate_id}/evaluate` | 可传 `{"validation_method":"auto"}`，或明确选择 `candidate_execution`、`full_ab`。等任务结束后重新读取详情和回放结论。评估本身不发布。 |
| 发布或驳回 | `POST /api/skill-candidates/{candidate_id}/validate` 或 `POST /api/skill-candidates/{candidate_id}/reject` | 按验证结论发布时传 `{"mode":"auto","candidate_revision":2}`；人工确认传 `mode: "confirm"`、刚审查的 `candidate_revision`，可加 `confirmation_reason`。`2` 只作示例。人工确认保留实际回放结论。驳回时可传 `candidate_revision`、原因分类 `category` 和说明 `reason`。 |
| 确认发布生效 | 重新读取候选详情；MA 再查 `GET /api/ma/connections/{connection_id}/releases` 和资源列表 | 核对内容来源、验证结论、发布人和版本。若业务结果返回独立 `ma.skill` 任务，再查 `GET /api/ma/skill-jobs/{job_id}`。MA 以成员绑定版本为准；通用 Agent 通过 [`GET /sync/skills`](./04-skill-sync.md) 拉取并加载。 |
| 恢复旧版内容（可选） | `GET /api/skills/{name}/versions` → `POST /api/skills/{name}/rollback?target_version=2` | 用实际目标版本替换 `2`。返回候选后，按同一流程评估、发布并回读；创建回滚候选不会切换线上版本。 |

## 4. 数据集和回放结果

| 操作 | API | 输入和验收 |
| --- | --- | --- |
| 分开查看两类数据集 | `GET /api/datasets`；`GET /api/datasets/{dataset_id}` | 列表可指定 `purpose=candidate_source` 或 `purpose=historical_regression`。候选来源由 TE 准备；检查来源和缺失材料，在对应候选的 `evaluate` 入口发起验证。 |
| 建立并运行历史回归 | `POST /api/datasets` → `POST /api/datasets/{dataset_id}/runs` | 创建时可传 `{"name":"历史回归","session_ids":["TE归档ID"]}`；确认有可用用例后，传 `{}` 用默认参数运行。保留返回的 `run_id`。 |
| 补充或导出历史用例（可选） | `POST /api/datasets/{dataset_id}/cases`；`GET /api/datasets/{dataset_id}/export` | 追加时传 `session_ids`，可带数据集的 `expected_revision`；导出后可核对用例及来源。 |
| 查看单条用例 | `GET /api/datasets/{dataset_id}/cases/{case_id}`；历史运行用 `GET /api/datasets/{dataset_id}/runs/{run_id}/cases/{case_id}` | 控制台用 `view=summary` 读取概要与附件清单，`view=material&index=...` 读取回放输入附件，`view=transcript` 只返回用户输入和 Agent 回复，按 `next_cursor` 传 `cursor` 续读。仅在原会话中记录且归档可用的附件用 `view=original_material&index=...` 读取。当前数据集可用 `revision` 固定版本。默认仍返回完整用例，`view=snapshot` 仅作为 API 保留。 |
| 读取回归结果 | `GET /api/datasets/{dataset_id}/runs/{run_id}`；`GET /api/datasets/{dataset_id}/runs/{run_id}/results/{case_id}` | 前者查运行和用例状态，后者查单条结果。 |
| 在工作台试跑未保存改动 | `POST /api/replay-lab/runs` → `GET /api/replay-lab/runs/{run_id}` | 提交 `skill_id`、`dataset_id`、`candidate_skill_md`；目标 Skill 必须已声明在数据集。可传 `expected_version` / `expected_tree_sha256` 核对基线。试跑不会发布。 |
| 查候选回放历史和产物 | `GET /api/replays/skill?candidate_id=...` → `GET /api/replays/{domain}/{run_id}?view=history` | 候选历史的 `domain` 用 `skill`。核对来源、候选版本和 Checklist；需要下载证据时，以实际记录中的内容哈希请求 `GET /api/replay-artifacts/{content_hash}`。 |
