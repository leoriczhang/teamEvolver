# 给 Agent 执行：MA 自进化核心 API 与策略清单

> **先选租户，配好分析模型并等测试成功，再接入方舟 MA。** 接入后 Worker 会自动采集和分析真实 Session；后续用这些 Session 生成候选、评估和发布，再用新会话验证改进。

[看动画：方舟 Agent 的 Skill 是怎样改进的？（1080p / 60fps）](../../assets/ma-evolution-replay-1080p60-zh.mp4) · [只看「按关联 Skill 分组」](../../assets/ma-skill-grouping-zh.mp4) · [中文字幕](../../assets/ma-evolution-replay-1080p60-zh.srt)。视频把租户画成 teamEvolver 工作空间，并用周报示例演示完整 A/B True Replay：同一份任务、两场独立会话、同一张验收清单。完整 A/B 是本例选择的验证方式；其他方式不是它的前置步骤。

视频定位：`00:00` 本期主题；`00:13` 一份被退回的周报；`00:38` 工作空间与凭证；`01:08` **单场会话分析：读轨迹、判价值、尝试提炼 Skill 经验**；`01:47` 从已分析的会话中筛选本轮输入；`02:13` 按关联 Skill 分组；`02:35` 分别生成候选修改和测试用例；`03:08` 在独立会话中对比新旧版本；`03:36` 发布并核对成员引用；`03:51` 用下一份周报验收。

从已部署的 teamEvolver 开始；还没有服务时，先执行[本地部署手册](./for-agents-ma-local-setup.md)。下表按首次接入、人工发布排列。控制面使用管理员登录态或服务 Root Key。凡返回 `202`，先轮询响应的 `status_url`（通常是 `GET /api/jobs/{job_id}`），再检查表中对应的业务结果。

## 一、接入：准备后面要用的凭证与 ID

首次进化前按[部署手册](./for-agents-ma-local-setup.md)预览并请用户确认 MA 证据范围。管理员用 `PUT /api/skill-evolution/settings` 写入 `revision` 和 `evolve.ma_evidence_ranges`。每项为 `{"connection_id":"…","skill_id":"…","skill_name":"film-production","min_version":55,"since":"2026-11-29T00:00:00+08:00"}`（示例值）。两项下限含边界，至少提供其中一个；同时提供时取交集。保存不会触发进化。普通手动及定时任务使用各自受理时的配置，按原生 Skill ID、实际使用版本和业务时间筛选后再取本轮上限。

验收：保存后 GET 回读检查租户、规则和新 `revision`。一轮进化结束后，查询该任务的结果，核对 `result.ma_evidence_ranges` 与 `result.sessions`。范围匹配数可能大于当轮处理数：每轮上限、已处理的证据、受理后才归档的会话都会影响数量。旧任务仅因发现时间被跳过的来源可重新入选，原任务历史保留。

| 步骤 / 谁操作 | 核心 API | 输入来源 → 完成标志 |
|---|---|---|
| 0 · 部署 Agent 确认服务就绪 | `GET /readyz` | 使用部署返回的控制台地址；`ready: true` 表示服务就绪。 |
| 1 · 管理员取得管理权限 | `GET /api/auth/status`；`POST /api/auth/bootstrap` 或 `POST /api/auth/login` | `needs_setup: true` 时初始化管理员；已有账号则登录。部署 Agent 也可用安装时生成的服务 Root Key 调管理 API。 |
| 2 · 管理员创建或选择客户租户 | 新建：`POST /api/tenants`。已有：`GET /api/tenants` → `GET /api/tenants/{tenant_id}/token` | 平台管理员新建时可传 `{"account_id":"acme","display_name":"示例团队"}`，取响应的 `tenant.tenant_id` 和 `agent_token`。已有租户由有权限的管理员读取；`available: false` 时使用原先保存的 Key。后续租户级请求头 `X-Tenant-Id` 填租户 ID，第 4 步的 `tenant_token` 填同一租户的 `agent_token`。 |
| 3 · 租户管理员配置分析模型 | `GET /api/model-settings` → `PUT /api/model-settings` → `POST /api/model-settings/test` | 询问分析模型在火山方舟还是 BytePlus，按[部署手册](./for-agents-ma-local-setup.md)选择 `base_url`。先读 `revision`，再提交该版本号、地址、该平台的模型 ID 和模型 Key。等待测试任务成功。 |
| 4 · 租户管理员创建 MA 连接 | `POST /api/ma/connections` | 单独确认 MA 在火山方舟还是 BytePlus，填写对应的 `provider`、`ma_base_url`、入口 `entry_agent_id` 和 `ma_api_key`；`display_name` 自定，`tenant_token` 来自第 2 步。响应的 `connection.connection_id` 用于后续 MA 请求。创建自动提交发现任务。 |
| 5 · 管理员确认连接对象 | `GET /api/ma/connections/{connection_id}`；`GET /api/ma/connections/{connection_id}/resources` | 用第 4 步的连接 ID；分别传 `kind=agent`、`kind=skill` 核对成员和 Skill。连接应为 `ready`。没有业务 Session 且未提供 Environment ID 时，可先在方舟做一次任务，或提供已知的初始环境 ID。 |
| 6 · 租户管理员确认进化策略 | `GET /api/skill-evolution/settings`；按需 `PUT /api/skill-evolution/settings` | GET 读取当前租户的策略和 `revision`，修改时传回该 revision。初次演示通常保留人工发布。可选值见下表。 |

## 二、运行：从方舟会话拿到 teamEvolver 候选

| 步骤 / 谁操作 | 核心 API | 输入来源 → 完成标志 |
|---|---|---|
| 7 · 业务用户做任务，Worker 采集 | 通常自动；手动补采：`POST /api/ma/connections/{connection_id}/collect` | 在已接入的方舟 Agent 上完成真实任务，等主会话和子线程结束。按编号补采传 `{"session_ids":["方舟原生Session ID"]}`，按时间扫描可传 `{}`。 |
| 8 · Worker 分析，管理员核对 | `GET /api/sessions/page`；`GET /api/sessions/{session_id}/stages`；`GET /api/sessions/{session_id}/content` | Worker 对采集内容做规范化、话题切分、会话分析和 Trace 分析，完成后归档。模型依据真实轨迹给出摘要、评分和价值判断；仅在实际使用 Skill 且有可靠因果证据时记录具体 Skill 经验。管理员用正式 Session ID 核对结果。**`valuable` 是会话的价值判断，`skill_experiences` 可以为空；下一步选的是会话。** |
| 9 · 管理员或调度器发起进化 | 手动：`POST /api/skill-evolution/trigger` | `{}` 按租户策略选本轮输入，已确认的 MA 证据范围由后端应用。指定历史会话可传 `{"session_ids":["第8步的正式Session ID"],"reprocess":true}`，复用已有分析；仅这种显式重处理可附 `target_skill` 限定目标。保留本轮进化 `job_id`。 |
| 10 · 管理员查本轮产出 | `GET /api/skill-evolution/jobs/{job_id}/result`；跨轮审计用 `GET /history` | 使用第 9 步的任务 ID。从 `result.evolutions` 中 `action: "candidate_created"` 的记录取 `candidate_id`。若没有候选，看分组跳过原因；此时没有可发布的对象。 |
| 11 · 管理员审查，Worker 评估 | `GET /api/skill-candidates/{candidate_id}/detail`；按需 `POST /api/skill-candidates/{candidate_id}/evaluate` | 用第 10 步的候选 ID 查证据、修改差异和 `candidate_revision`。自动评估已完成就读结果；否则提交评估，任务完成后重新查详情。评估只出结论，不发布。 |

### 展开第 9 步：「立即进化」到底做什么

`POST /api/skill-evolution/trigger` 提交一轮 `skill.evolve`。HTTP 返回时拿到的是任务 ID；要到 Worker 完成后，才知道哪些 Skill 有候选、哪些分组跳过。

提交前可先 `GET /api/skill-evolution/preview`。`eligible` 是当前待处理的 Session 数，`limit` 为每轮配置上限，`batch` 是本轮预计取数，`remaining` 是预计留给后续轮次的数量。`active_job_id` 非空时先等该任务完成，再重新预览。预览不预留会话和名额，不触发任务。

| 阶段 / 谁执行 | 实际动作 |
|---|---|
| ① API 受理 | 校验租户管理员权限；请求体只接受 `session_ids`（最多 200 个正式 ID）和 `reprocess`。在短事务内记录受理时间、操作者和当时的配置 revision，并把任务入队，返回 `202`、`job_id`、`status_url`。客户端重试同一请求可复用 `Idempotency-Key`。 |
| ② Worker 固定输入 | 获取本租户进化租约，同租户已有一轮正在执行则稍后重试。默认选受理前已入库、判为 `valuable`、且该 ID 和内容哈希组合未消费的 Session；首次执行保存输入清单，重试复用。读取内容时校验哈希及既有分析结果。指定 `reprocess: true` 必须给非空 ID 列表，复用分析，不重新采集或评分。 |
| ③ Worker 按 Skill 分组 | 每组结合当前会话、去重后的有效历史证据、当前 Skill 文件、待审候选与验证反馈。普通业务会话按独立 Session 数和用户数检查门槛；同一 MA 主会话拆成多个片段仍只算一个来源。达不到门槛或该 Skill 的候选正在验证，会记录跳过原因。 |
| ④ Worker 并行做提案和测试题 | 一路由模型决定修订、新建、续写或合并候选，也可决定不改；另一路从相同证据独立生成测试用例，不读取本轮提案。这里只是在出题，还没跑 A/B。规划跳过时不等待不再需要的用例工作。 |
| ⑤ Worker 保存分组结果 | 有提案时生成文件差异和静态检查结果，两路工作完成后再核对基线与候选 revision；过期提案不会覆盖新修改。保存候选文件、来源、理由、测试用例及版本信息。开启 `auto_evaluate` 时另行提交 `skill.validate`；验证受理受阻时保留候选和原因。 |
| ⑥ Worker 结束本轮 | 各组成功处理后，统一标记本批输入已消费，并写入 `sessions`、`candidates_queued` 和 `evolutions`。跳过也是正常结果；整轮失败则不执行最终消费，重试可复用成功分组的记录。`candidates_queued` 是产出候选的分组数，不是验证通过或发布的数量。 |

查结果：先访问 `status_url`，成功后取 `GET /api/skill-evolution/jobs/{job_id}/result`。看 `result.evolutions[].action`：`skip` 读 `rationale`；`candidate_created` 取 `candidate_id` 和 `candidate_revision` 进入候选评审。线上 MA 版本是否变化，仍以第 12–13 步的实际发布与回读为准。

## 三、发布：确认目标成员实际用上了新版

| 步骤 / 谁操作 | 核心 API | 输入来源 → 完成标志 |
|---|---|---|
| 12 · 管理员决定发布或驳回 | `POST /api/skill-candidates/{candidate_id}/validate` 或 `POST /api/skill-candidates/{candidate_id}/reject` | 正常发布传 `{"mode":"auto","candidate_revision":2}`，把 `2` 换成第 11 步审查过的 revision。驳回则本轮结束，线上版本不变。 |
| 13 · Worker 写入方舟，管理员核对 | 重查候选详情；`GET /api/ma/connections/{connection_id}/releases`；`GET /api/ma/connections/{connection_id}/resources`（`kind=skill`） | 用第 4 步的连接 ID。确认发布回读成功，再核对目标成员的 `bound_version` / `bound_versions`。若返回独立 `ma.skill` 任务 ID，可用 `GET /api/ma/skill-jobs/{job_id}` 查具体写入结果。只看到 `latest_version` 增加，不代表成员已切换。 |
| 14 · 业务用户验证效果 | 在方舟**新开 Session**，无需再调用发布 API | 用目标成员做同类任务，例如检查新周报是否主动注明数字来源。旧 Session 保留旧快照；新会话结束后可回到第 7 步。 |

## 进化与发布策略：三个开关分别决定什么

控制台入口：「进化与实验 → 进化链路 → Skills 自进化」。以下是租户级策略；已接入客户以第 6 步 GET 返回的值为准。

| 决定什么 | 字段 | 可选值 | 新租户默认 |
|---|---|---|---|
| 什么时候发起进化 | `evolve.evolution_trigger_mode` | `manual` 手动触发；`automatic` 定时触发 | `manual` |
| 候选生成后是否自动评估 | `validation.auto_evaluate` | `true` 自动提交；`false` 留待人工发起 | `false` |
| 验证通过后谁决定发布 | `validation.publish_mode` | `manual` 人工发布；`automatic` 自动流程验证通过后发布 | `manual` |

**对照第 0–14 步：人工和自动直接改变三个动作的发起方式。**

| 步骤 | 人工时 | 自动时 |
|---|---|---|
| 9 · 发起进化 | 管理员点「立即进化」或调用 `trigger`。 | 调度器检查间隔、是否有在途任务，以及租户未消费的有价值会话数和用户数；条件满足才入队。仍可手动触发。两种入口都由 Worker 按 Skill 分组检查证据。 |
| 11 · 发起评估 | `auto_evaluate=false`：生成候选后停下；要先看评估结果，管理员点「开始评估」。 | `auto_evaluate=true`：生成候选时自动提交验证。人工和自动发起的评估都由 Worker 执行。 |
| 12 · 决定发布 | `publish_mode=manual`：自动评估即使通过也停在候选，等待管理员按验证结论发布或驳回。 | `publish_mode=automatic` 且开启自动评估：自动流程通过验证后继续发布。关闭自动评估时，单独调用 `evaluate` 仍只评估；要发布需另行调用 `validate`。 |

第 0–5 步是接入前置条件，第 6 步是设置策略。第 7 步 MA 自动采集由连接的 `poll_interval_seconds` 控制，第 8 步入库分析由 Worker 执行；把进化设为手动不会关闭它们。第 10 步查候选或跳过原因是读操作，不会推进流程。第 13 步无论谁发起发布，都由 Worker 写方舟并回读；第 14 步新开业务会话验收，不会被自动发布代做。

| 常用组合 | 触发 / 评估 / 发布 | 适用情况 |
|---|---|---|
| 首次演示（新租户默认） | 手动 / 自动 / 人工 | 点「立即进化」，看本轮证据和评估结果，再决定是否发布。 |
| 日常试运行（MA 通用模板） | 定时 / 自动 / 人工 | 系统持续提候选，管理员决定哪些值得上线。 |
| 自动上线 | 定时 / 自动 / 自动 | 系统验证通过后继续发布；仍以方舟回读和成员实际挂载为准。 |

**证据门槛：**新租户默认每组至少 2 个独立 Session（`min_group_sessions`）、2 位用户（`min_group_users`）；[MA 通用模板](../../../examples/managed-agents/generic.json)改为 2 个 Session、1 位用户。每轮最多读取 100 个 Session（`evolution_max_sessions`），定时间隔默认 600 秒（`evolution_interval_seconds`，可设 60–604800 秒）。这些字段都放在 `evolve` 下。达到数量只是允许规划，仍可能跳过。

**单个候选的操作：**第 11 步可选 `validation_method`：`auto`（系统选择）、`experience_review`（核对证据）、`candidate_execution`（只跑新版）、`full_ab`（同一任务跑新旧版）。第 12 步的 `mode: "auto"` 表示按验证结论发布，`"force"` 是管理员对该候选强制采纳，不是租户策略。若关闭 `auto_evaluate`，新候选会停下来，即使 `publish_mode` 为 `automatic` 也不会自行上线。

接口细节：[MA 连接与云端回读](../../zh/api/24-managed-agents.md) · [进化、验证与发布](../../zh/api/10-validation.md)。
