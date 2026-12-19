# teamEvolver｜下一批 Harness 与 Agent 接入优先级

核对日期：2026 年 12 月 18 日。原调研基于官方文档、TE 代码和本机已有的 Pi；其后在隔离环境安装目标版本并测试。下文的“可接”表示技术入口清楚，实际归档状态见本表。

本批实现后的版本与验收记录（和下文调研时的版本分开）：

| 渠道 | 核对的发行线 | 实际验证范围 |
| --- | --- | --- |
| OpenCode | [2.6.3](https://opencode.ai/update/api/latest/cli/npm)；`opencode-ai` 仍是 1.x 包 | CLI 完成实际工具任务，`experimental.idle` 插件触发官方导出；隔离 TE 回读为 `archived`，答复和工具回执一致。 |
| Pi Agent | [1.10.0](https://www.npmjs.com/package/@earendil-works/pi-coding-agent/v/1.10.0) | CLI 完成实际工具任务，扩展从活动分支采到原始工具回执；隔离 TE 回读为 `archived`。 |
| Qoder | [CLI 1.2.0](https://changelog.qoder.cn/cli)；[国际发布日志](https://changelog.qoder.com/cli)同版 | 实际二进制已启动，任务前要求登录；测试覆盖当前发行包中可核对的 JSONL 记录结构。 |
| Cursor | [Linux Desktop 下载渠道](https://api2.cursor.sh/updates/download/golden/linux-x64/cursor/latest)指向 3.35.4 | 适配器测试覆盖会话、生成 ID 关联和成功/中断分流；未登录桌面端实测。 |
| Hermes Agent | [v1.0.7](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.7) | 测试覆盖按授权目录接收单一 CLI 会话、配对工具和过滤子会话；当前环境未运行最新版。 |
| 千问办公 | [国内桌面 2.7.1](https://docs.qwenwork.cn/release-notes/desktop)；[国际桌面 2.1.0](https://docs.qwenwork.ai/release-notes/desktop) | 走桌面本地 Skill 上报，测试覆盖配置、项目授权和 Runtime 标签。未在实机核验，未启用企业 HTTP Hook。 |
| ZCode | [4.2.1](https://zcode.z.ai/cn/changelog)，随包 Agent 为 `0.18.4` | 随包 Agent 在隔离环境完成实际工具任务，TE 回读为 `archived`。归档中的答复、工具结果和测试 Skill 版本一致；不读取或保留临时 transcript。 |
| Kimi Code | [CLI 2.10.1](https://moonshotai.github.io/kimi-code/zh/release-notes/changelog.html) | 交互 CLI 在隔离环境完成实际工具任务，TE 回读为 `archived`，确认最终答复、配对工具回执和测试 Skill 版本。 |

实机测试使用本机测试模型接口和独立 TE PostgreSQL；未写入线上租户。实施入口见[接入日常开发 Agent](../docs/zh/agent-integrations/04-developer-agents.md#其他桌面与终端-agent)。

## 本批范围：OpenCode、Cursor、千问办公、Qoder、Hermes Agent、Pi Agent

六个都有接入路径。建议先用本机 **Pi Agent** 做隔离验证，再并行实现两类适配器：**OpenCode** 走原生插件，**Cursor / Qoder** 走本地 Hook；之后接 **Hermes CLI** 和 **千问办公企业版**。如果已有千问办公企业试点，可提前核验回调字段，不必等待其它渠道。

| 渠道 | 首版做法 | 当前证据和需要实测的边界 |
| --- | --- | --- |
| **Pi Agent** | TypeScript 扩展监听 `agent_settled`，从 `sessionManager.getBranch()` 读取当前分支，用 `toolCallId` 配对调用与结果。 | 本机 `pi --version` 为 `0.84.2`，对应构建的类型定义已有上述接口。`agent_end` 可能先于自动重试、压缩或续跑结束；整个 JSONL 包含多条分支，不能整文件当一条会话。相对于已安装 Skill，先验证成功读取 `SKILL.md` 的路径和版本；`/skill:name` 展开应按实际记录单独验证。[扩展](https://docs.pi.dev/latest/extensions#agent-events) · [会话格式](https://docs.pi.dev/latest/session-format) · [Skills](https://docs.pi.dev/latest/skills) |
| **OpenCode** | 在固定版本上用 V2 插件订阅 `session.idle`，后台读会话消息及工具结果。 | 验证一轮是否真的结束、子会话如何归属，以及原生 `skill` 工具结果能否对到 TE 当前安装版本。V1 与 V2 插件不共用入口。[V2 插件](https://opencode.ai/docs/build/plugins/migrate-v1#migrate-events-and-cleanup) · [会话 API](https://opencode.ai/v1/docs/sdk/#sessions) |
| **Cursor** | 先接本地 Agent Chat。完成 Hook 只入队，在后台按 `conversation_id`、`generation_id` 读取授权工作区的新增轮次。 | `transcript_path` 可空。验证缺路径时 `afterAgentResponse` 与工具事件是否足够对齐真实轮次；证据不足则不报完整会话。暂不覆盖 Tab 和云端 Agent。[Cursor Hooks](https://cursor.com/docs/agent/hooks) |
| **Qoder** | 这里指开发产品：先选 CLI，之后用同样的队列验证 IDE。两端有 `Stop`/`SessionEnd` 和 `transcript_path`。 | IDE 文档还列出 `Skill` 工具，并说明可读 JSONL；CLI 与 IDE 各自核对记录格式及可选字段。QoderWork 是另一款办公产品，不沿用上述转录契约。[CLI Hooks](https://docs.qoder.com/cli/hooks-reference) · [IDE Hooks](https://docs.qoder.com/extensions/hooks) |
| **Hermes Agent** | 先接 CLI 的一个指定 profile。插件用 `on_session_end` 记录完成与中断状态，按会话 ID 用官方 JSONL 导出取消息；验证 `post_tool_call` 或导出中 `skill_view` 的真实结果。 | `on_session_end` 在每次运行收尾时触发，失败、中断也可能触发。Gateway `agent:end` 的消息与回复可能截断，只适合作为信号。Hermes 原生 Skill 更新与 TE 发布的 Skill 分开管理，避免覆盖；Gateway 后续按已授权渠道扩展。[Hooks](https://hermes-agent.nousresearch.com/docs/user-guide/features/hooks/) · [会话导出](https://hermes-agent.nousresearch.com/docs/user-guide/sessions/) · [Skill 读取](https://hermes-agent.nousresearch.com/docs/guides/work-with-skills/) |
| **千问办公 QwenWork** | 先验证企业 HTTP Hook：组合 `UserPromptSubmit`、`PostToolUse`、`Stop`，按会话与配对工具 ID 检查是否能还原完整轮次。桌面端可独立试验上传 `te-connect`。 | 企业版 `last_assistant_message` 可缺省，`transcript_path` 只指向客户端本地文件，远端不能直接打开。桌面命令 Hook 有工具结果，但公开合约没有保证最终全文；没有实机回执前，不把导入 Skill 或收到 Hook 算成会话接通。[企业 HTTP Hook](https://docs.qwenwork.ai/developer/misc/hooks-integration) · [桌面 Hook](https://docs.qwenwork.ai/desktop/hooks) · [Skills](https://help.aliyun.com/zh/qwenwork/skills-3) |

首轮共用 TE Session v2、既有租户授权、脱敏、去重与回执；每个渠道仍应保留原生解析，不靠模型补写缺失记录。验证顺序是：新会话成功归档 → 能回读真实工具结果和 Skill 版本 → 需要时再验证隔离回放。

下文保留原调研的备选清单，供后续扩展；其中列出的其他渠道不在本批。

## 怎么判断值得接

TE 已有 Codex、Claude Code、DeepSeek Harness、Trae、WorkBuddy、豆包工作和独立的方舟 MA 接入。新渠道优先看四件事：能否在任务完成后拿到原始多轮输入、回复和工具回执；能否确认用过哪份 Skill 及其版本；接入能否限制在已授权项目或实例；这个渠道能覆盖什么现有渠道做不到的场景。回放是另外一项能力，只有能隔离启动会话、挂载固定候选并回读真实结果时才标记为可回放。[TE 接入协议](../docs/zh/agent-integrations/01-protocol-v2.md) · [TE Replay Adapter](../docs/zh/api/03-replay-branch.md)

覆盖度只作参考。Stack Overflow 2026 该题有 12,255 名答题者，过去一年使用过 GitHub Copilot 的占 58.7%、Cursor 25.5%、Google Antigravity 16.0%、Open Code 13.6%、Windsurf 6.5%。这是可多选的开发者调查，不能拿 Copilot 品牌比例当 CLI 使用比例，也不能代表 TE 租户或国内办公场景。[调查原表](https://survey.stackoverflow.co/2026/ai/data/ai-code-agent)

## 原调研备选清单

| 优先级 | 候选与范围 | 已核实的接入点 | 先验证什么 |
| --- | --- | --- | --- |
| **P0 · 首个原生插件** | **OpenCode 本地运行时** | V2 插件 `ctx.event.subscribe()` 的官方示例处理 `session.idle`，可用会话 API 读消息；SDK 给出 `{info, parts}`，可区分主会话与子会话。V1 文档确认有原生 `skill` 工具；V2 提供工具执行后 Hook 和 Skill API。 | 先锁一个实机版本验证工具结果、Skill 名/路径与版本绑定。V1 和 V2 插件契约不同，不承诺兼容两个版本。`idle` 只作为触发信号，确认当前轮真实结束后再入队。[V2 插件迁移](https://opencode.ai/docs/build/plugins/migrate-v1#migrate-events-and-cleanup) · [SDK](https://opencode.ai/v1/docs/sdk/#sessions) · [Skills](https://opencode.ai/v1/docs/skills/) |
| **P0 · 桌面覆盖** | **Cursor Agent 桌面端** | `stop`、`afterAgentResponse`、`postToolUse` 等 Hook，公共输入有 `conversation_id`、`generation_id`、`workspace_roots` 和可空的 `transcript_path`。官方 2.4 发布记录确认编辑器和 CLI 都支持 Agent Skills；部分旧文档仍写 nightly，以目标版本实测为准。 | 优先采桌面 Agent Chat。核验会话文件可用性、授权工作区归属、工具调用 ID 和团队 Skill 正文读取；Tab 行内补全与 Cloud Agent 不纳入同一适配器。[Hook 协议](https://cursor.com/docs/agent/hooks) · [2.4 发布说明](https://cursor.com/changelog/2-4) |
| **P0 · 通用智能体试点** | **OpenClaw 自托管 Gateway，先选一个 Agent** | 官方 Gateway 运行流区分生命周期、助手与工具事件；插件有会话生命周期和工具 Hook，Skills 有项目、工作空间和受管目录。文档明确外部 Harness 可见的事件不等于其完整原生历史。 | 首轮只接内置运行时上的授权私聊，按已绑定的 Gateway、Agent 与会话识别来源。排除群聊、心跳和定时消息；验证工具回执、真实 Skill 读取，以及不会同 Codex/其他 Harness 的本地上报重复入库。[Agent Loop](https://docs.openclaw.ai/concepts/agent-loop) · [Hook 参考](https://docs.openclaw.ai/plugins/hooks/reference) · [Skills](https://docs.openclaw.ai/tools/skills) |
| **P1 · Google 生态** | **Antigravity CLI 或 IDE，先做一个** | `Stop` 的通用载荷含 `conversationId`、`transcriptPath`；App、CLI、IDE 各有持久日志目录。CLI 的 `stream-json` 另给出工具结果和最终答复，可用于受控运行。Google 确认 2026-06-18 起 Gemini CLI 不再服务个人版、Google AI Pro 与 Ultra 档位；这个公告不等于所有企业旧实例都停止。 | 本机 Hook 验证最终轮次与工具回执；能找到 JSONL 并不等于能对上 Skill 内容与版本。Gemini CLI 只在明确的存量需求下单独做。[Antigravity Hooks](https://antigravity.google/docs/hooks/) · [CLI 结构化流](https://antigravity.google/docs/cli/headless/#streaming-json) · [Google 发布记录](https://docs.cloud.google.cn/gemini/docs/codeassist/release-notes) |
| **P1 · 覆盖广，先做 CLI** | **GitHub Copilot CLI / VS Code Copilot** | CLI 的 `agentStop` 给 `sessionId` 和 `transcriptPath`；官方也记录 `session-state/<sessionId>/events.jsonl`。VS Code 的 **Copilot** 会话目标与 CLI 共用 Hook 约定；旧 **Local** 是另一套 `Stop` 和可选的 `transcript_path`，格式不承诺稳定。VS Code 还支持手动导出聊天 JSON。 | 先做 CLI 并验证 `agentStop` 与最终答复落盘顺序；再测 VS Code 的 Copilot 会话目标。旧 Local 不新做自动采集；GitHub Cloud Agent 独立评估。[GitHub Hook 参考](https://docs.github.com/en/copilot/reference/hooks-reference#hook-event-input-payloads) · [CLI 会话目录](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-config-dir-reference#automatically-managed-files) · [VS Code Hook 选择](https://code.visualstudio.com/docs/agent-customization/hooks#_choose-the-hook-implementation-for-your-session) · [导出会话](https://code.visualstudio.com/docs/agents/run/sessions/session-history) |
| **P1 · 国内 CLI** | **Qwen Code** | 官方命令 Hook 文档列出 `Stop`、`SessionEnd` 与工具事件；有项目及用户级 Skills 目录，也有单独的 `qwen serve` SSE 模式。 | 第一版用本地命令 Hook，保留目录信任设置。核验目标版本 Hook 给出的会话来源、压缩后的续接，以及正文和工具回执是否可完整提取；daemon 单独验证。[Hooks](https://qwenlm.github.io/qwen-code-docs/en/users/features/hooks/) · [Skills](https://qwenlm.github.io/qwen-code-docs/en/users/features/skills/) · [Daemon](https://qwenlm.github.io/qwen-code-docs/en/users/qwen-serve/) |
| **P1 · 易复用的 IDE 适配器** | **Windsurf Cascade** | `post_cascade_response_with_transcript` 异步给出完整本地 JSONL 路径，公共字段含 `trajectory_id` 与单轮 `execution_id`；原文包含工具细节，官方说明记录结构可变、最多保留 100 个 transcript 文件。支持工作区和全局 Skills。 | 适合复用 Cursor 的队列与授权机制，保留独立解析器。只取增量；确认日志的文件读取证据对应 Skill 正文。没有试点用户时排在 Cursor 之后。[Cascade Hooks](https://docs.windsurf.com/windsurf/cascade/hooks#post_cascade_response_with_transcript) · [Cascade Skills](https://docs.windsurf.com/windsurf/cascade/skills) |
| **P1 · 国内 CLI 备选** | **Kimi Code CLI** | 官方 `Stop` 文档列出 `transcript_path` 和最终回答；另有 `StopFailure`、`Interrupt` 等事件，支持 Skill 调用。 | 可与 Qwen Code 共用 Hook 骨架。实测 Transcript 的工具回执、轮次恢复、Skill 加载证据，不以 Stop 载荷的最终回答替代证据。[Kimi Hooks](https://moonshotai.github.io/kimi-code/en/customization/hooks.html) · [Skill 命令](https://moonshotai.github.io/kimi-cli/zh/reference/slash-commands.html) |
| **P1 · 国内办公首选（有企业试点）** | **千问办公 QwenWork** | 可上传 Skill；企业 HTTP Hook 有 `UserPromptSubmit`、`PostToolUse`、`Stop`。`PostToolUse` 给出 `tool_use_id` 和执行结果，`Stop.last_assistant_message` 可缺省，共用字段中的 `transcript_path` 指向客户端本地文件。 | 企业回调可与现有办公客户端共用 Session v2，不共用本地采集器。核验如何绑定企业用户、正确拼轮和处理回复缺失；远端接收服务不能据本地路径读取正文；确认企业档位与目标客户端支持。[阿里云 Hook](https://help.aliyun.com/zh/qwenwork/hooks) · [旗舰版 Hook](https://docs.qwenwork.ai/developer/misc/hooks-integration) · [技能](https://help.aliyun.com/zh/qwenwork/skills-3) |
| **P2 · 国内开发及办公备选** | **Qoder CLI / QoderWork** | Qoder CLI 的 `Stop`、`SessionEnd` 公共字段明确定义 `transcript_path`，并支持 Agent Skills；QoderWork 另有本地命令 Hook、`PostToolUse` 和 `Stop`，但公开的 `Stop` 没承诺最终回复或 transcript 路径。 | 开发侧可先复用其他 CLI 的 Hook 接入；办公侧单独核对合法的全文出口。不把 CLI 的转录契约沿用到 QoderWork。[Qoder CLI Hook](https://docs.qoder.com/cli/hooks-reference.md) · [CLI Skills](https://docs.qoder.com/en/cli/Skills) · [QoderWork Hook](https://docs.qoder.com/qoderwork/hooks.md) |
| **P2 · 有试点再做** | **Cline / Goose** | Cline 的 `TaskComplete` 有稳定任务标识，但该事件本身是任务元数据；Goose 有官方 Session 导出。 | Cline 验证 IDE 与 CLI 是否都有同等正文；Goose 先做官方导出导入，不依赖内部数据库。[Cline Hook 参考](https://docs.cline.bot/features/hooks/hook-reference) · [Goose Session 导出](https://block.github.io/goose/docs/guides/goose-cli-commands/) |
| **按需 · 云端开发 Agent** | **Cursor Cloud / Devin** | Cursor SDK 提供结构化 `run.conversation()`；Devin v3 企业接口支持按会话分页读取消息，组织 API 也有会话入口。 | 只做有授权的实例/API 拉取。先核查工具和 Skill 版本证据能否取到，以及产物能否脱离临时链接保存；不要从 IDE Hook 推断云端覆盖。Cursor 旧 v0 conversation API 不做新依赖。[Cursor SDK](https://cursor.com/docs/sdk/typescript) · [Devin Session Messages](https://docs.devin.ai/api-reference/v3/sessions/get-enterprise-session-messages) |

## 托管业务 Agent 和自研框架

这类接入按已授权的应用或 Agent 拉取。先跑通 Session，业务平台的工具、工作流、技能与 TE 的版本化 Skill 分别记录。

| 候选 | 优先条件与已核实能力 | 主要缺口 |
| --- | --- | --- |
| **扣子 Coze** | 有一个业务智能体愿意暴露可访问的会话 ID，就值得做第一条云端业务试点。轮级接口可取 `answer`、`function_call`、`tool_response`；用户原话需用授权的会话消息接口或调用侧记录补齐。[对话消息](https://docs.coze.cn/developer_guides/list_chat_messages) · [会话消息列表](https://docs.coze.cn/developer_guides/list_message) | 先区分 API 对话与其他渠道的可见范围；验证输入、工具、回执能配对。不能假定所有已发布 Agent、全部历史或 Skill 版本都可读。 |
| **飞书 Aily** | 有实际飞书办公智能体时优先。官方支持按当前用户或应用列出会话、读取轮次；开放平台有会话消息读取接口。[Aily Open API](https://aily.feishu.cn/hc/1u7kleqg/t973w36g) · [消息列表](https://open.larkoffice.com/document/aily-v1/aily_session-aily_message/list) | 核验实际应用授权能看到哪些渠道、工具执行和具体技能版本。不能用飞书机器人收消息功能当运行时证据。 |
| **Dify** | 适合先给一个可控制 API 调用入口的项目接入。`/messages` 可按会话和 `user` 读取问答，新 Agent 模式还支持 `agent_thought` 事件，其中有工具、输入和执行观察。这里的事件名不代表应采集模型内部推理。[新 Agent API](https://docs.dify.ai/en/api-reference/guides/agent) · [会话历史](https://docs.dify.ai/en/api-reference/conversations/list-conversation-messages) | API 与 Dify WebApp 会话按渠道隔离；按 App 类型验证节点与工具结果。只有问答时，只做 Session，不标 Skill 使用。[身份与渠道](https://docs.dify.ai/en/api-reference/guides/end-user-identity) |
| **LangGraph / LangSmith** | 若目标是覆盖自研 Agent，优先在拥有运行代码的一侧转成 TE v2；已使用 LangSmith 时可读 Thread 和历史 State，作为数据源方案。[Thread API](https://docs.langchain.com/langsmith/use-threads) · [历史接口](https://docs.langchain.com/langsmith/agent-server-api/threads/get-thread-history-post) | State 或 Trace 能保留什么由应用决定；需约定业务用户、原始回复、工具配对和 Skill 版本。没有实际租户需求，不先做通用遥测转接。 |
| **OpenHands SDK / Pi** | 如果 TE 要找一个自己能控制的回放运行时，优先考察 OpenHands SDK：有只追加的事件记录，区分用户/助手消息、工具动作与执行观察。Pi 的扩展与 SDK 更适合嵌入本地 CLI 流程。[OpenHands 事件](https://docs.openhands.dev/sdk/arch/events) · [Pi 扩展](https://docs.pi.dev/latest/extensions) | 先选其一，用真实任务测试独立工作区、固定 Skill 版本和跨轮连续性。能拿到 SDK 事件不代表已兼容对应产品的所有历史会话。 |

n8n 适合有实际工作流需求时接执行详情。其 [Executions API](https://docs.n8n.io/connect/n8n-api/executions) 可读取已保留的执行数据，[日志流](https://docs.n8n.io/log-streaming/) 能推送执行及工具事件；是否可拼成多轮 Session，取决于流程是否保留稳定的会话关联。

## 实施建议

1. **先验证事件接入，再复用通用采集逻辑。** Pi 和 OpenCode 各用自己的插件及会话接口；Cursor、Qoder 用本地 Hook 做标记、后台读取，只上传授权范围内的新增完整轮次。沿用 `runtime.type`、租户 Key + `user_id`、本机队列、去重、脱敏和 TE 上报回执。现有 `capture.enqueue` 只接受受支持的 Runtime、标准化 `Stop`/`SessionEnd` 和受限目录下的 JSONL，不能靠增加一个向导选项或套用别的解析器完成新接入。[本机采集实现](../teamEvolver/client/capture.py) · [Session 转换](../teamEvolver/client/transcripts.py)
2. **把三项能力分开验收。** 可接入 = 拿到 `archived` 回执；Skill 使用可证 = 真实工具调用与回执表明正文被读取，且能对上本机安装的 Skill 版本/哈希；可回放 = 能固定候选版本、隔离执行并读回真实产物。会话正文可用但没有版本证据时，保留会话并标注版本未知。不要从 Skills 目录的存在或助手自述反推实际调用。
3. **通用层先做“证据转换”，不接管运行。** 多个本地适配器共用增量游标、工具关联和身份校验。以后若 TE 自己托管或代理会话，可以尝试用 Agent Client Protocol（ACP）统一采集 `session/prompt`、`session/update` 和 `stopReason`；它只能看到经过该接口的流量，不能替其他编辑器导出历史，也不保证带上 Skill 版本。[ACP Prompt Turn](https://agentclientprotocol.com/protocol/prompt-turn)
4. **每个渠道先跑一个真任务和一个负例。** 在试点租户的同一项目里做多轮任务，逐轮核对业务时间、输入和回复、配对的工具调用与回执、已读 Skill 及版本、控制台来源列和 `archived` 回执。重复触发或重启后不重复入库，未获授权的项目不起传输。WorkBuddy、豆包工作已发布接入包，先补齐同一验收口径的实机回执；这和新渠道调研可以并行。
