# True Replay

True Replay 对每个 Test Dataset Case 打开相互隔离的 Baseline 与 Candidate 会话，使用相同的 query、材料、Context、模型、工具和限制，唯一差异是 treatment（被验证的 Skill 集合或 Memory 内容）。

## 执行过程

每个分支由 `team_replay/execution.py:run_branch` 执行：

1. 租户绑定的 ReplayAdapterFactory 打开独立会话；第一轮只发送数据集 query。
2. 收集真实 Agent 回复、轨迹、产物和指标（`AgentObservation`）。
3. 独立裁判（`team_replay/judging.py:judge_checklist`）按 Checklist 给出逐项证据，判定完成门禁。
4. 未通过时，Judge 结合原用户逐轮的 Query、回放中已提出的要求和最新验收证据，从未通过项中选择本轮追问，没有固定条数。独立用户模拟器只收到选中的要求；对确认的缺陷要求修改，对证据不足的项目要求补交可核验的成品。
5. 在同一会话继续交互，所有项目都有通过证据才完成。默认不限轮数；主动取消、达到显式上限或发生阻断执行的故障时，保存未完成结果，不进入效率比较。

客户适配器接触不到 Checklist、裁判状态或未披露要求。反馈只表达当前目标与缺口，不含条目 ID、评分和 A/B 内部用语。裁判不可用时 fail closed。

长工具轨迹按最多 60,000 字符分段交给模型提取原文证据，逐条核对引用确实存在于对应分段，保留来源哈希与位置。所有分段都处理后才进入最终裁判，原始轨迹仍完整归档；摘录不是完整轨迹，缺少摘录不能证明某事未发生。最终裁判仍直接读取产物元数据与受限的视觉输入。任何分段失败、引用无法核对或最终文本超出预算，均标记裁判不可用，不静默丢弃证据或宣布完成。

## 判定

`team_replay/policy.py:progressive_replay_decision` 先看 Checklist，再看效率：

| 场景 | verdict | decision_basis |
| --- | --- | --- |
| 任一分支裁判不可用 | inconclusive | `checklist_judge_unavailable` |
| 双方 Checklist 都未完成 | inconclusive | `both_checklists_incomplete` |
| 任一 Checklist 缺失 | inconclusive | `checklist_missing` |
| Candidate 未完成 | inconclusive | `candidate_checklist_incomplete` |
| Candidate 完成、Baseline 未完成 | inconclusive | `baseline_checklist_incomplete` |
| 双方都完成 | 进入效率比较 | 见下表 |

效率比较（`team_replay/metrics.py:objective_replay_decision`）以交互轮次为主指标，工具调用数和总 Token 为次指标：

| 条件 | verdict |
| --- | --- |
| `interaction_turns` 减少 | accept |
| `interaction_turns` 增加 | reject |
| 轮次持平，次指标有改善且无退步 | accept |
| 轮次持平，次指标有退步 | reject |
| 全部持平或指标不可用 | inconclusive |

指标缺失记为 `unavailable`，不补 0。双方未全部完成时只保存实际指标，`efficiency.comparison_ready=false`，不计算指标差值或胜负。每个结论保留证据、对话、披露记录与 Adapter revision。

## 运行入口

| 入口 | 任务 | 说明 |
| --- | --- | --- |
| Candidate 验证 | `skill.validate` | 固定 Candidate、Baseline 版本、`replay` 配置和 Adapter revision |
| 数据集运行 | `dataset.run` | `POST /api/datasets/{id}/runs`，冻结数据集 revision 和当前 Skill 版本 |
| 显式 Replay | `replay.run` | `POST /api/replays/{skill\|memory}`，调用方提供完整 Baseline/Candidate treatment |
| 实验工作台 | `replay.run` | `POST /api/replay-lab/runs`，对未保存的 Candidate `SKILL.md` 运行 |
| Memory Replay | `memory.replay` | 见 [Memory 体系](./04-memory.md) |
| Adapter 测试 | `replay.run` | `POST /api/replay-adapter/code/test`，仅服务 Root Key |

所有运行都先持久化完整输入（`GET /api/replays/{domain}/{run_id}/input` 可查看）再执行，Worker 重领后从已完成 Case 续跑。

Candidate 验证逐 Case 写入检查点，按 `replay.concurrency`（1–2）并发执行 Case；每个 Case 的 Baseline 与 Candidate 并行执行。`GET /api/replays/skill/{run_id}` 返回 `total`、`completed`、`succeeded`、`failed` 及逐 Case 状态。分支超时记为失败并继续其他 Case，重领不重复执行已记录的 Case。绑定新 Adapter 不会自动重跑历史候选；需再次提交候选 `evaluate`，受理时固定新 revision。

数据集目录分为「历史回归数据集」和「候选来源数据集」。历史回归集用于确认既有表现是否退化。具备 MA 来源的开放 Candidate 会由 Worker 按候选 ID、revision 和文件树自动准备来源集：只从候选直接引用的 Session 或变更文件引用的证据取材，保留真实请求，模型生成并核对独立 Checklist。来源集不套用历史回归自动纳入的三轮交付条件；缺少原材料或不能核实的引用会列为未覆盖。新 revision 生成新数据集，旧记录保留。

正式的受控验证固定当次来源集，再从独立历史回归集中抽取最多三条同 Skill、同 MA 连接的可回放原题，排除候选曾引用的 Session 和重复用例。两组结果分别展示；等待来源集时不启动回放，缺少一类或有未覆盖来源时不能判定双线验收通过。正式验证保留现有 A/B 门禁，两支使用相同真实任务、材料和 Checklist；旧 Session 不接收消息。Worker 重试复用固定的数据集版本和采样结果。

候选评审详情的“所有数据集回放内容”展示每个数据集的结论、三项效率指标、全部 Case 的 A/B 对话、Checklist 证据、工具轨迹和产物。`replay.datasets` 保存逐数据集结果与冻结输入，`replay.sampling` 保存采样数量。

## 并发与限制

`replay` 模块配置（`tenant_configs`）：

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `concurrency` | 2 | 每租户同时运行的 Replay 槽位，由 `resource_leases` 控制 |
| `timeout_seconds` | 0 | 单分支总时限；0 表示不设截止，正值至少 30 秒 |
| `max_interactions` | 0 | 0 表示不限轮数；可设置正整数轮数，达到上限也不将未通过项算完成 |
| `llm_model_id` | 空 | 裁判与用户模拟器使用的模型，空则用租户模型配置 |

配置中不允许出现 Key 或密码类字段。

## Test Dataset

数据集为 `team-replay.dataset` 格式，顶层 `skills[]` 声明关联 Skill 集合，每个 Case 包含：

| 字段 | 说明 |
| --- | --- |
| `case_id` | Case 标识 |
| `query` | 首轮输入 |
| `skill_ids` | 本 Case 实际安装的 Skill 子集 |
| `checks` | Checklist 项：`id`、`text`、`kind`（`output` / `trajectory`），可选 `polarity: must_not` |
| `materials` | 输入文件 |
| `provenance` | 来源 Session 等 |
| `replay` | 原有 `progressive_disclosure.batch_size` 仅用于旧数据集兼容，不限制新回放的追问数量 |

数据集保存为不可变 revision（`dataset_revisions`），编辑使用 `expected_revision` 乐观锁。接口见 [ReplayAdapterFactory 与 Replay API](../api/05-replay-branch.md)。

租户可以在 Replay 配置中设置 `dataset_synthesis_automatic: true` 和 `dataset_synthesis_skill: <skill-name>`，开启独立合成。Worker 检查最近 14 天关联该 Skill 的已归档会话，每租户最多同时处理一项，受理间隔至少 5 分钟。通过准入和素材检查的 Case 直接保存到「数据集」，不等候选、评测或发布，也不会自动发起回放。已保存过的来源不会重复合成，删除过的数据集也不会被自动补回。

从历史会话自动合成 Case 时，至少需要三轮有证据的真实交付。有附件的会话当前只支持首轮图片：Worker 优先使用会话已归档的完整图片，缺失的飞书 JPEG 原图可从显式授权的聊天找回。Worker 配置 `TEAMEVOLVER_LARK_CLI` 为 CLI 的绝对路径，配置 `TEAMEVOLVER_FEISHU_IMAGE_SOURCES` 为 `{"tenant-id":{"ma-connection-id":["oc_chat_id"]}}`，并为服务运行身份配置可持续的飞书用户授权。Worker 核对 MA 文件记录及飞书原消息，按 SHA-256 保存实际字节；数据集导出和回放读取保存的副本。图片找不全、校验不一致或出现在后续轮次时，不会生成缺附件的 Case。

## 相关文档

- [Checklist 门禁](./07-checklist.md)
- [进化闭环](./02-evolution-loop.md)
- [ReplayAdapterFactory 与 Replay API](../api/05-replay-branch.md)
