# teamEvolver

> **让一个 Agent 在真实任务中学到的做法，成为整个团队可以复用的 Skill。**

[![GitHub Stars](https://img.shields.io/github/stars/leoriczhang/teamEvolver)](https://github.com/leoriczhang/teamEvolver/stargazers)
[![GitHub Forks](https://img.shields.io/github/forks/leoriczhang/teamEvolver)](https://github.com/leoriczhang/teamEvolver/forks)
[![最近提交](https://img.shields.io/github/last-commit/leoriczhang/teamEvolver/main)](https://github.com/leoriczhang/teamEvolver/commits/main/)

[和 Agent 开始](#和-agent-开始) · [核心能力](#核心能力) · [控制台展示](#控制台展示) · [完整文档](./docs/README.md) · [English](./README.en.md) · [MIT License](./LICENSE)

## 产品定位

teamEvolver 是 Agent 团队的能力进化控制面。业务 Agent 继续用自己的模型和工具完成任务；teamEvolver 从这些任务里找出值得复用的做法，帮助团队判断该改哪个 Skill，以及改完是否有效。

同事用 Agent 写周报，连续两周都要追问：“这几个数字来自哪张表？” 如果问题出在周报 Skill 漏了标注来源，teamEvolver 可以从这些会话中提出一项具体改动：**交付周报时，为每个关键数字附上来源。** 团队可以看到改动依据哪次追问，在真实 Agent 上检验效果，再决定是否发布给其他成员。

## 和 Agent 开始

**你可以全程和编程 Agent 对话，不用打开 teamEvolver 控制台。** 服务启动后，编程 Agent 可以在你的权限范围内通过 [API](./docs/zh/api/05-operations.md) 完成接入、发起 Skill 进化、查看验证结果和发布版本。想亲自查看会话或对比改动时，再打开控制台即可。

把仓库克隆到本地，用编程 Agent 打开项目目录，在对话框里说：

```text
帮我安装并启动这个项目。
```

服务启动后，在同一个对话里继续说：

- **已有 Managed Agents（MA）：** “帮我接入已有的 MA。”
- **使用自有 Agent：** “帮我接入自己的业务 Agent。”

需要你选择平台或确认配置时，编程 Agent 会主动询问。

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

## 核心能力

| 团队想做什么 | teamEvolver 提供什么 |
| --- | --- |
| 从不同 Agent 收集实际任务 | 自动采集 MA 会话、从外部数据源拉取，或由自有 Agent 按协议上报。 |
| 把一次有用的做法留给下次 | 提炼适用于特定场景的经验，随所属 Skill 发布；需要修改步骤时，提出带会话依据和文件差异的候选。 |
| 验证改动是否有效 | 在实验工作台用数据集测试改动。候选执行回答“新版能否完成任务”；True Replay 对同一任务做受控对照，判断是否更省轮次、工具调用或 Token。 |
| 管理团队版本 | 保留发布记录和验证结论；MA 成员使用云端挂载版本，自有 Agent 从团队 Skill 库拉取版本。 |
| 复用会话之外的知识 | 按需连接 OpenViking，维护团队 Memory，把已有资料整理为 Wiki 或 Skill 候选。 |

## 控制台展示

[![工作台：近七天的会话去向、Skill 调用趋势、使用排名与进化产出](./docs/assets/teamEvolver-console-dashboard.png)](./docs/assets/teamEvolver-console-dashboard.png)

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
