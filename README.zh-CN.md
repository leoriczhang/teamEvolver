<p align="center">
  <img src="./docs/assets/readme/logo.png" width="96" height="96" alt="TeamEvolver Logo">
</p>

<h1 align="center">TeamEvolver</h1>

<p align="center">
  <b>让 Skill 从多个真实交互任务里进化，用真实回放验证进化真实有效，再把好版本分享给每个 Agent。</b>
</p>

<p align="center">
  <a href="./README.md">English</a> · 简体中文
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-2563eb?style=flat-square&labelColor=1f2328">
  <img alt="License MIT" src="https://img.shields.io/badge/License-MIT-15803d?style=flat-square&labelColor=1f2328">
  <img alt="Deploy Self-hosted" src="https://img.shields.io/badge/Deploy-Self--hosted-0f766e?style=flat-square&labelColor=1f2328">
  <img alt="Hermes supported" src="https://img.shields.io/badge/Hermes-supported-e5484d?style=flat-square&labelColor=1f2328">
  <img alt="Codex · Claude Code · Trae" src="https://img.shields.io/badge/Codex-Claude%20Code%20%C2%B7%20Trae-24292f?style=flat-square&labelColor=1f2328">
  <img alt="Managed Agents supported" src="https://img.shields.io/badge/Managed%20Agents-supported-6d4fd6?style=flat-square&labelColor=1f2328">
</p>

<p align="center">
  <a href="#why">为什么是 TE</a> · <a href="#loop">进化闭环</a> · <a href="#replay">真实回放</a> · <a href="#memory">Agent Memory</a> · <a href="#connect">接入</a> · <a href="#console">控制台</a> · <a href="#architecture">架构</a> · <a href="#start">快速开始</a> · <a href="#docs">文档</a>
</p>

<p align="center">
  <img src="./docs/assets/readme/hero-zh-2x.gif" width="900" alt="主片：多个真实交互任务触发 Skill 候选，经真实回放验证后发布，下个会话直接用上新版本">
</p>

<p align="center"><sub>主片：12 秒看懂一轮进化闭环（多个真实交互任务 → 候选 → 真实回放 → 发布回流）。</sub></p>

**支持的生态**

<p>
  <img src="./docs/assets/readme/logos/codex.svg" width="16" height="16" alt=""> Codex &nbsp;
  <img src="./docs/assets/readme/logos/claude-code.svg" width="16" height="16" alt=""> Claude Code &nbsp;
  <img src="./docs/assets/readme/logos/kimi-code.png" width="16" height="16" alt=""> Kimi Code &nbsp;
  <img src="./docs/assets/readme/logos/trae.svg" width="16" height="16" alt=""> Trae &nbsp;
  <img src="./docs/assets/readme/logos/hermes-agent.png" width="16" height="16" alt=""> Hermes Agent &nbsp;
  <img src="./docs/assets/readme/logos/opencode.svg" width="16" height="16" alt=""> OpenCode &nbsp;
  <img src="./docs/assets/readme/logos/cursor.svg" width="16" height="16" alt=""> Cursor &nbsp;
  <img src="./docs/assets/readme/logos/deepseek.svg" width="16" height="16" alt=""> DeepSeek &nbsp;
  <img src="./docs/assets/readme/logos/qoder.svg" width="16" height="16" alt=""> Qoder &nbsp;
  <img src="./docs/assets/readme/logos/pi-agent.svg" width="16" height="16" alt=""> Pi Agent &nbsp;
  <img src="./docs/assets/readme/logos/zcode.png" width="16" height="16" alt=""> ZCode &nbsp;
  <img src="./docs/assets/readme/logos/workbuddy.svg" width="16" height="16" alt=""> WorkBuddy &nbsp;
  <img src="./docs/assets/readme/logos/doubao-work.png" width="16" height="16" alt=""> 豆包工作 &nbsp;
  <img src="./docs/assets/readme/logos/qwenwork.svg" width="16" height="16" alt=""> 千问办公 &nbsp;
  <img src="./docs/assets/readme/logos/managed-agents.svg" width="16" height="16" alt=""> 火山方舟 Managed Agents &nbsp;
  <img src="./docs/assets/readme/logos/managed-agents.svg" width="16" height="16" alt=""> BytePlus Managed Agents
</p>

<p align="center">
  <img src="./docs/assets/readme/onboarding-zh-2x.gif" width="900" alt="三句话完成部署与接入：一句话让 Agent 部署 TeamEvolver，下载 te-connect Skill 分享给团队成员，成员一句话接入自己的 Agent">
</p>


> **TeamEvolver 是个人与团队共用的 Skill 大脑中台（SkillHub）：把多个真实交互任务里的优秀做法沉淀成 Skill，同步到所有电脑、Agent 和团队成员，并用真实回放保证进化真实有效。**
>
> 个人 OPC 用它统一管理多个 Agent 和多台电脑，团队用它把优秀经验变成所有人的能力；不换模型，不改 Agent 工作方式。

**如果只记四件事：**

| 你能得到什么 | 怎么做到 |
| --- | --- |
| **从真实交互任务里进化**<br>`evidence → candidate` | 每条候选都能追到用户原话、会话轮次与具体文件差异；证据不足就不改。 |
| **真实回放防退化**<br>`true replay · A/B` | 来源用例验“修好了”，历史回归用例验“没弄坏”；两组合格才算通过。 |
| **经验与 Memory 沉淀**<br>`experience · memory` | 经验归并进 Skill 而不是越积越散；团队 Memory 支持快照回放对比。 |
| **接入已有 Agent**<br>`codex · claude · trae · hermes` | Managed Agents / Langfuse / Doris / 桌面 CLI / 一套 HTTP API，Agent 继续用自己的模型和工具。 |

<a name="why"></a>
## 为什么需要 TeamEvolver

多数 Agent 每次会话都从零开始：同一类追问、同一种返工，换个会话又出现。TE 不训练新模型，也不接管你的 Agent——它把多个真实交互任务里的反馈变成可审阅的 Skill 改动，再用过去和当前的真实任务验证，最后按版本发布。

<p align="center">
  <img src="./docs/assets/readme/why-zh-2x.gif" width="900" alt="两轮任务对比：没有沉淀时每次任务都从零开始；有 TE 后反馈变成 Skill 版本，第二次直接做对">
</p>

<p align="center"><sub>为什么是 TE：把一次性的纠正，变成下一次任务默认就会做的事。</sub></p>

<a name="loop"></a>
## 一轮进化，是怎么闭环的

每轮从会话入库开始：先做强制分析，再按被引用或注入的 Skill 分组，分三路并行产出候选与测试集，汇合后跑真实回放，通过才发布。发布后的新版本成为下一轮基线。

<p align="center">
  <img src="./docs/assets/readme/flow-zh.svg" width="1000" alt="进化闭环流程图：会话入库、强制分析、按 Skill 分组后分三路并行（参考经验、技能进化、测试集），汇合到真实回放校验与审核发布，新版本回流到下一轮">
</p>

- **参考经验**：只改 `references/experience/` 下的 Markdown，走轻量检查与人工发布。
- **技能进化**：改 `SKILL.md`、脚本或其他文件，按分组走 improve / create / merge，必须过真实 A/B 回放。
- **测试集**：与技能进化并行，只生成真实回放用例与 Checklist，不读取本轮候选。

<a name="replay"></a>
## 真实回放：修好了，也没弄坏

一次改动要同时回答两个问题：原来漏掉的要求补上了吗？过去已经合格的要求还保留吗？TE 用两组真实用例做 A/B：**候选来源用例**验改善，**历史回归用例**验不退化。至少一条来源用例改善、且所有选中用例无退化才算通过；缺材料或结果不可判定，不算通过。

<p align="center">
  <img src="./docs/assets/readme/replay-zh-2x.gif" width="900" alt="真实回放 A/B：基线 v41 未附来源，候选 v42 补上来源，历史回归用例保持正确">
</p>

<p align="center"><sub>真实回放：基线与候选在同一用例上左右并排对照。</sub></p>

| 判定项 | 要求 |
| --- | --- |
| 候选来源用例 | 至少一条改善，证明来源问题确实修好 |
| 历史回归用例 | 所有选中用例均确认未退化；一处退化不能靠别处改善抵消 |
| 材料缺失 / 不可判定 | 不算通过，不用于发布 |
| 仅改 `references/experience/` | 可走轻量检查（不代表真实 Agent 跑过） |

<a name="memory"></a>
## Agent Memory：记得住，也验证有没有用

Memory 保存事实、偏好与背景，Skill 描述可复用的做法。TE 通过 OpenViking 保存个人与团队 Memory，并记录聚合与变更；需要比较变更效果时，用 **Memory Replay** 检查不同快照下 Agent 的表现。

<p align="center">
  <img src="./docs/assets/readme/memory-zh-2x.gif" width="900" alt="Agent Memory 与 OpenViking：个人与团队 Memory 存储、任务检索引用，并用 Memory Replay 对比不同快照下的表现">
</p>


<a name="connect"></a>
## 接入已有 Agent，不改变它的工作方式

一套中心 API + Worker + PostgreSQL，同时服务桌面 CLI、云端 Managed Agents 与自己的 Agent。接入后，Agent 继续使用自己的模型、工具、工作区与执行环境。

| 会话在哪里 | 接入方式 |
| --- | --- |
| 火山方舟 / BytePlus Managed Agents | 设置 → 接入中心 → Managed Agents 自动采集：新建连接后「发现资源」，核对成员与挂载版本 · [Managed Agents 接入指南](./docs/zh/agent-integrations/02-managed-agents.md) |
| Langfuse / Doris | 数据源拉取：只读凭据，先预览再正式拉取；需要持续采集时设置时间与频率 · [数据源指南](./docs/zh/guides/05-datasource-onboarding.md) |
| 桌面 / CLI Agent<br><sub>Codex、Claude Code、Trae、Hermes、OpenCode、Cursor 等</sub> | 安装 `te-connect`；Hermes 执行 `hermes plugins enable teamevolver-default` 后在授权项目开新 CLI 会话 · [逐客户端说明](./docs/zh/agent-integrations/04-developer-agents.md) |
| 自己的 Agent / 服务端 | 用一套 HTTP API 上报真实用户会话；需要真实回放时再接入回放适配器 · [会话上报 API](./docs/zh/agent-integrations/01-protocol-v2.md) · [回放分支](./docs/zh/api/03-replay-branch.md) |

<a name="console"></a>
## 控制台一瞥

控制台把同一条链路画成四栏：接入与分析、技能进化、经验与测试集、验证与发布。点任意 LLM 节点即可查看并编辑对应 Prompt 与参数。

<p align="center">
  <a href="./docs/assets/readme/console-zh.png"><img src="./docs/assets/readme/console-zh.png" width="900" alt="TeamEvolver 控制台实拍：Skills 自进化链路四栏布局"></a>
</p>

<p align="center"><sub>控制台实拍 · Skills 自进化链路（点击图片放大）。其他页面见<a href="./docs/zh/guides/03-console.md">控制台指南</a>。</sub></p>

<a name="architecture"></a>
## 架构：一套控制面，接入所有 Agent

编程 Agent 和 Web 控制台通过同一套 API 操作。API 接受请求，Worker 在后台完成采集、分析、真实回放和发布；两者使用同一镜像，可按角色分别部署。

<p align="center">
  <img src="./docs/assets/readme/arch-zh.svg" width="1000" alt="系统架构图：编程 Agent 和 Web 控制台调用 TeamEvolver API，API 与 Worker 通过 PostgreSQL 交换任务，Worker 执行真实回放、发布 Managed Agents Skill、按需读写 OpenViking">
</p>

PostgreSQL 保存会话、候选和发布记录；Managed Agents Skill 的正式版本和成员挂载以云端为准。组件职责和租户边界见[架构总览](./docs/zh/concepts/01-architecture.md)，部署方式见[生产部署](./docs/zh/guides/02-deployment.md)。

<a name="start"></a>
## 快速开始

1. 克隆仓库：`git clone https://github.com/leoriczhang/teamEvolver.git`
2. 用编程 Agent 打开仓库，对它说：**“帮我安装并启动这个项目。”** 只需部署一套中心 API、Worker 和 PostgreSQL。
3. 打开「设置 → 接入中心」选择会话来源，或直接告诉 Agent 你的场景：

| 个人开发 | 已有 Managed Agents | 自己的 Agent |
| --- | --- | --- |
| “帮我把这台机器上的 Codex 和 Trae 接到现有 TE，只用当前项目的会话参与进化。” | “帮我接入已有的 Managed Agents，列出发现的成员，以及每个成员实际挂载的 Skill 版本。” | “帮我用 API 上报一条真实会话，再检查它是否已经归档。” |

接入后，也可以继续问：“这次候选改了什么？依据哪条会话？有没有跑过回放？” Agent 可在你的权限范围内通过[管理 API](./docs/zh/api/05-operations.md)查到这些记录。

<details>
<summary><strong>展开：按场景配置进化与判定细则</strong></summary>

| 场景 | 建议起点：会话数 / 用户数 | 用什么判断值得推广 |
| --- | --- | --- |
| 个人，多机多 Agent | 2 / 1 | 两次独立任务都需要同一项修正，先审差异、手动发布，再在另一台机器的新会话试用 |
| 团队，共用一个或多个 Agent | 3 / 2 | 两位成员都在周报里追问数字来源，把标注来源加入周报 Skill 后真实回放另一位成员过去合格的周报 |
| B 端，服务企业客户 | 3 / 2 | 客户材料不能共享时按客户分租户，用该客户的真实验收任务做真实回放 |
| C 端，面向大量用户 | 10 / 5 | 从不同用户反复遇到的问题起步，来源用例与历史回归用例一起验证 |

- **进化黑名单**：把驳回理由整理成约束，下一轮进化和经验提炼参考它，而非硬性拦截。
- **按环节决定自动化**：可只定时提炼经验，也可自动提出候选、提交验证，由负责人发布。
- **业务定义什么叫做好**：各自用自己的 Skill、真实用例和验收清单，共用审阅、真实回放和版本发布机制。
- 证据不足时，本轮可以不生成候选；跳过原因和发布条件见[进化与发布](./docs/zh/concepts/02-evolution-loop.md)和[配置说明](./docs/zh/guides/01-configuration.md)。

</details>

<a name="docs"></a>
## 文档

| 我想…… | 入口 |
| --- | --- |
| 第一次部署与使用 | [快速开始](./docs/zh/getting-started/01-quickstart.md) · [控制台指南](./docs/zh/guides/03-console.md) |
| 接入会话 | [Managed Agents 接入](./docs/zh/agent-integrations/02-managed-agents.md) · [数据源拉取](./docs/zh/guides/05-datasource-onboarding.md) · [桌面 Agent 接入](./docs/zh/agent-integrations/04-developer-agents.md) · [会话上报 API](./docs/zh/agent-integrations/01-protocol-v2.md) |
| 理解进化与验证 | [进化与发布](./docs/zh/concepts/02-evolution-loop.md) · [回放与数据集](./docs/zh/concepts/04-true-replay.md) · [架构总览](./docs/zh/concepts/01-architecture.md) |
| 开发与部署 | [配置说明](./docs/zh/guides/01-configuration.md) · [生产部署](./docs/zh/guides/02-deployment.md) · [仓库开发约定](./AGENTS.md) |

<p align="center"><sub><a href="./LICENSE">MIT License</a> · <a href="./README.md">English</a> · 简体中文 · <a href="./docs/README.md">完整文档</a></sub></p>

<p align="center">
  <a href="https://www.star-history.com/#leoriczhang/teamEvolver&Date"><img alt="TeamEvolver Star 趋势" src="https://api.star-history.com/image?repos=leoriczhang/teamEvolver&amp;type=date&amp;legend=top-left"></a>
</p>
