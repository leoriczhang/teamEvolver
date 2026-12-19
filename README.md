# teamEvolver

> **TeamEvolver（TE）从真实任务中提出 Skill 改进，让团队用旧任务验证新做法，再把有效的版本分享给其他 Agent。**

[![GitHub Stars](https://img.shields.io/github/stars/leoriczhang/teamEvolver)](https://github.com/leoriczhang/teamEvolver/stargazers)
[![GitHub Forks](https://img.shields.io/github/forks/leoriczhang/teamEvolver)](https://github.com/leoriczhang/teamEvolver/forks)
[![最近提交](https://img.shields.io/github/last-commit/leoriczhang/teamEvolver/main)](https://github.com/leoriczhang/teamEvolver/commits/main/)

[和 Agent 开始](#和-agent-开始) · [按场景配置](#按场景配置进化) · [接入中心](#从接入中心开始) · [验证与防退化](#如何判断新版有没有退化) · [控制台展示](#控制台展示) · [完整文档](./docs/README.md) · [English](./README.en.md) · [MIT License](./LICENSE)

- **知道为什么改。** 从“这几个数字来自哪张表？”到“周报里的关键数字要附来源”，候选里能对照用户原话和 Skill 的具体改动。
- **看得出有没有退步。** 回放曾经漏标来源的周报，验新版能否补上；再跑过去合格的周报，验金额和格式是否仍然正确。
- **一次改进，多处复用。** 一个人可以在不同机器上的 Codex、Claude Code 和 Trae 之间同步已发布的 Skill；多人也可以共同改进业务 Agent 使用的同一份 Skill。

## 和 Agent 开始

第一次部署 TE？用编程 Agent 打开克隆好的仓库，对它说：**“帮我安装并启动这个项目。”** 如果已经有 TE 服务，可以跳过部署，直接选一句符合你场景的话：

- **个人开发：**“帮我把这台机器上的 Codex 和 Trae 接到现有 TE，只用当前项目的会话参与进化。”
- **已有 MA：**“帮我接入已有的 MA，列出发现的成员，以及每个成员实际挂载的 Skill 版本。”
- **自研 Agent：**“帮我按协议上报一条真实会话，再检查它是否已经归档。”

接入后，也可以继续问：“这次候选改了什么？依据哪条会话？有没有跑过回放？” Agent 可在你的权限范围内通过[管理 API](./docs/zh/api/05-operations.md)查到这些记录。

## 按场景配置进化

一台笔记本上的 Codex 和另一台机器上的 Claude Code、Trae 可以组成一个人的 Agent 团队：各自在授权项目里工作，把会话上报给同一个 TE 租户，再同步已发布的团队 Skill。多人也可以共用一个 Agent，或各用自己的工具。**同一人跨机沿用同一个 `user_id`；不同人各用自己的 ID。** 这样 TE 才能区分“一个人多次遇到”和“多个成员都遇到”。改动按所属 Skill 提出；接入同一租户不会让不同职责的 Agent 全部改用同一套流程。

下面是**试点建议，不是内置预设**。先在目标租户的「设置 → 进化设置 → 运行策略」开启「自动 Skill 进化」，按表填写「最少独立会话数」和「最少不同用户数」。它们是提出正式 Skill 改动的证据门槛，达标也可能没有值得修改的内容；同一会话多聊几轮仍只算一次。

| 场景 | 建议起点：会话数 / 用户数 | 用什么判断值得推广 |
| --- | --- | --- |
| 个人，多机多 Agent | 2 / 1 | 两次独立任务都需要同一项修正，例如交付代码前补跑项目测试。先审差异、手动发布，再在另一台机器的新会话试用。 |
| 团队，共用一个或多个 Agent | 3 / 2 | 两位成员都在周报里追问数字来源。把标注来源加入周报 Skill，再用另一位成员过去合格的周报检查原有格式是否保留。 |
| B 端，服务企业客户 | 3 / 2 | 若客户的材料和交付规则不能共享，按客户分租户。用该客户的真实验收任务回放，例如核对合同摘录是否仍标页码；由业务负责人看结果再发布。 |
| C 端，面向大量用户 | 10 / 5 | 从不同用户反复遇到的问题起步，例如退货助手漏问订单状态。来源用例验漏问，历史用例覆盖普通退货和例外订单，避免修好一种就破坏另一种。 |

会话少时先看「进化 → 会话」里实际归档了多少独立用户。若上游所有会话都使用同一个服务账号，调低门槛也不能证明问题跨用户出现。「自动进化间隔（秒）」控制检查频率，「每轮会话上限」控制一次最多处理多少条；提高频率不会增加证据。只想积累经验时，可关闭自动进化，选择「独立定时提炼」。[配置说明](./docs/zh/guides/01-configuration.md)

## 从接入中心开始

先[启动中心 TE](./docs/zh/getting-started/01-quickstart.md)，选目标租户，测试分析模型。只需部署一套中心 API、Worker 和 PostgreSQL。在「设置 → 接入中心」按会话实际产生的位置选入口：

| 会话在哪里 | 接入步骤 | 第一条成功记录怎么看 |
| --- | --- | --- |
| 火山方舟 / BytePlus Managed Agents（MA） | 「MA 自动采集」→ 新建连接 → 选平台，填连接名称、入口 Agent ID、MA Key →「保存并发现资源」。 | 在「成员与 Skill」核对成员及挂载版本，在「会话采集」查已结束的任务。[MA 接入指南](./docs/zh/agent-integrations/02-managed-agents.md) |
| Langfuse（或 Doris）已有会话 | 运维为 Worker 配置只读数据源凭据（Langfuse 用 `LANGFUSE_PULL_*`）。在「数据源拉取」绑定已保存的 Adapter 版本，测试连接，预览一小段时间后正式拉取；需要持续采集时再设时间和时区。 | 在「进化 → 会话」核对用户、工具和归档结果。预览不会入库，读取 Langfuse 也不会给原 Agent 安装 Skill。[数据源指南](./docs/zh/guides/05-datasource-onboarding.md) |
| 个人或团队的桌面 / CLI Agent | 「Runtime 主动上报」→「查看 Agent 接入信息」，下载 `te-connect`。每台机器安装或导入 Skill，新开会话说“安装并配置 TE Skill”。把地址、租户 ID 和 Key 粘到本机配置窗口，勿发进对话。选择 Runtime、上报项目、是否参与进化和是否同步已发布 Skill。 | 在授权项目完成一条新任务，凭回执查 `te session status EXTERNAL_ID`；发布后在各机核对同步版本，再开新会话使用。[逐客户端说明](./docs/zh/agent-integrations/04-developer-agents.md) |
| 自研应用 / 服务端 Agent | 在「Runtime 主动上报」取租户凭据，服务端按[接入协议 v2](./docs/zh/agent-integrations/01-protocol-v2.md) 提交会话，传真实用户的稳定 ID；需要分发时接入 Skill 拉取。 | 按上报的会话 ID 查归档；需要真实回放时另行绑定 [Replay Adapter](./docs/zh/api/03-replay-branch.md)。 |

**桌面生态的上报方式不同。** Codex、Claude Code 用本机 Hook；Trae、WorkBuddy、豆包工作、千问办公和 DeepSeek Harness 可由 `te-connect` Skill 在授权范围内上报，Harness 也支持指定的 JSONL 来源。OpenCode 2、Cursor Desktop、Qoder CLI、Hermes、Pi、ZCode 和 Kimi Code 有各自的 Hook 或插件适配。先确认客户端类型和支持版本；桌面本地配置不会随账号同步到云任务。

## 如何判断新版有没有退化

在「设置 → 进化设置 → 回放与发布」分别选择「自动提交验证」和「验证通过后」的发布方式。试点建议先选「人工审核发布」；需要自动验证时，先确认 MA 连接已开启隔离回放，或为自有 Agent 绑定可执行的 Replay Adapter。采集、生成候选、验证和发布各有自己的结果。

以周报 Skill 的改动为例，同时选两组真实任务做完整 A/B：**候选来源用例**检查原来漏掉的数据来源是否补上；**历史回归用例**检查过去已经正确的金额、格式和交付物是否保留。对同一用例固定输入和环境，分别运行基线和候选。两组一起验证时，至少一条来源用例要有改善，所有选中用例都须能确认未退化；一处退化不能靠另一处改善抵消。缺材料或结果不可判定时，不算通过。

仅修改 `references/experience/` 下的 Markdown 可以走轻量检查，不代表真实 Agent 跑过。只运行候选能看到它交付了什么，也不能替代受控对照。查看[回放与数据集](./docs/zh/concepts/04-true-replay.md)了解判定细节；发布后，MA 核对目标成员挂载，桌面端核对实际拉取的版本。

## 技术亮点：你能控制 Agent 怎样进化

- **进化黑名单：让下一轮参考驳回理由。** 例如，“客户甲要求附内部表格”不该变成所有周报的规则。管理员可将驳回反馈整理成黑名单，审阅并启用。之后新受理的进化和经验提炼任务会把它读作提示词约束，并非硬性拦截。
- **按环节决定自动化程度。** 可以只定时提炼经验，也可以设置证据门槛，让 TE 自动提出候选、提交验证，由负责人发布。候选有独立改动组时可只采纳其中几组；内容一变，旧验证结论就失效。[进化与发布](./docs/zh/concepts/02-evolution-loop.md)
- **业务定义什么叫做好。** 周报验数字出处，客服验退货条件。各自用自己的 Skill、真实用例和验收清单，共用 TE 的审阅、回放和版本发布机制。自研 Agent 可按协议上报会话，要实际执行回放再接 Replay Adapter。

## 进化闭环

```mermaid
flowchart LR
    A["真实任务会话"] --> B["分析：哪里做得好，哪里返工"]
    B --> C["提出 Skill 候选"]
    C --> D["按改动范围验证"]
    D --> E["审查与发布"]
    E --> F["成员使用新版本"]
    F -->|产生新的业务会话| A
```

以周报为例，下面四个问题可以直接问编程 Agent。如果想亲自核对，也可以在控制台查看同一份记录。

| 你想知道什么 | 去哪里看，看什么 |
| --- | --- |
| 为什么改？ | 在「进化 → 会话」找到同事追问来源的那一轮，核对当时实际用的是哪个 Skill 版本。 |
| 具体改了什么？ | 在「进化 → 候选」对照来源与文件差异：候选是否把“标注来源”写进了交付步骤？生成候选时，线上版本仍然不变。 |
| 真的试过吗？ | 看验证方式和记录。经验审阅只核对依据；候选执行能确认真实 Agent 是否交付了带来源的周报；要判断是否减少追问，可以用 [True Replay](./docs/zh/concepts/04-true-replay.md) 对同一任务做受控对照。 |
| 谁用上了新版本？ | 在「进化 → 发布历史」核对发布结果。MA Skill 直接发布到 MA 云端，可再查目标成员挂载的版本；自有 Agent 从团队 Skill 库拉取已发布版本。 |

跟着周报例子走一遍：[第一次 MA Skill 进化](./docs/zh/getting-started/02-for-humans-ma-first-evolution.md)。证据不足时，本轮可以不生成候选；跳过原因和发布条件见[进化与发布](./docs/zh/concepts/02-evolution-loop.md)。

## 控制台展示

[![工作台：近七天的会话去向、Skill 调用趋势、使用排名与进化产出](./docs/assets/workbench-overview-cf3a61ad.png)](./docs/assets/workbench-overview-cf3a61ad.png)

工作台实拍（演示数据）。左图按天展示会话进入 Skill 进化或经验提炼的情况，右图展示 Skill 的调用趋势和排名，下方汇总候选、经验和正式发布数。其他页面见[控制台指南](./docs/zh/guides/03-console.md)。

## 系统架构

编程 Agent 和 Web 控制台通过同一套 API 操作。API 接受请求，Worker 在后台完成采集、分析、回放和发布。两者使用同一镜像，可按角色分别部署。

```mermaid
flowchart LR
    C["编程 Agent / Web 控制台"] --> A["teamEvolver API"]
    A -->|记录任务| P[("PostgreSQL")]
    W["teamEvolver Worker"] <-->|领取任务、写回结果| P
    W -->|执行回放| R["业务 Agent 运行环境"]
    W -->|发布 MA Skill| M["MA 云端"]
    W -->|按需读写知识| O["OpenViking"]
```

PostgreSQL 保存会话、候选和发布记录；MA Skill 的正式版本和成员挂载以 MA 云端为准。组件职责和租户边界见[架构总览](./docs/zh/concepts/01-architecture.md)。

<details>
<summary><strong>项目结构：从哪里读源码</strong></summary>

| 路径 | 职责 |
| --- | --- |
| [teamEvolver/](./teamEvolver/) | 平台入口、API 和 Worker 运行时、数据库、身份与配置 |
| [session_ingestion/](./session_ingestion/) | 会话接入、分析与归档 |
| [team_skills/](./team_skills/) | Skill 库、经验、候选、进化与发布；[team_replay/](./team_replay/) 负责回放与数据集 |
| [team_ma/](./team_ma/) | MA 连接、会话采集、云端版本及成员挂载 |
| [team_memory/](./team_memory/) | 团队 Memory 聚合与维护；[team_miner/](./team_miner/) 从资料中挖掘 Skill 与知识 |
| [web-ui/](./web-ui/) | React 控制台 |

开发约定、依赖边界和验证命令见 [AGENTS.md](./AGENTS.md)。

</details>

## 文档

| 我想…… | 入口 |
| --- | --- |
| 了解控制台各页面的用途 | [控制台指南](./docs/zh/guides/03-console.md) |
| 了解自有 Agent 如何上报会话、拉取 Skill | [接入协议 v2](./docs/zh/agent-integrations/01-protocol-v2.md) |
| 了解部署方式和各组件的职责 | [本地快速开始](./docs/zh/getting-started/01-quickstart.md) · [生产部署](./docs/zh/guides/02-deployment.md) · [架构总览](./docs/zh/concepts/01-architecture.md) |
| 让编程 Agent 执行接入和进化操作 | [MA 本地启动与接入手册](./engineering/ma/for-agents-ma-local-setup.md) · [MA 进化 API 操作清单](./engineering/ma/for-agents-ma-evolution-api.md) |

## Star 趋势

[![teamEvolver 在 GitHub 上的累计 Star 数随日期的变化](https://api.star-history.com/image?repos=leoriczhang/teamEvolver&type=date&legend=top-left)](https://www.star-history.com/#leoriczhang/teamEvolver&Date)
