# teamEvolver

[English](./README.en.md) · [文档](./docs/README.md) · [MIT](./LICENSE)

teamEvolver 从真实 Agent 会话中发现可以复用的做法，把它们整理为 Skill 经验或提出 Skill 改动。团队可以在控制台查看来源、比较版本、运行回放并发布。Agent 仍在自己的运行环境里处理业务。

- **接入：**采集方舟 MA 会话、绑定外部数据源，或让自有 Agent 按协议上报。
- **进化：**查看会话分析、Skill 候选及其文件差异。按需经验随所属 Skill 发布。
- **验证：**用真实 Agent 执行候选，或做受控 A/B；在候选回放记录和发布历史中查看各自的结论。
- **共享：**通过团队 Skill 库向通用 Agent 分发版本；MA Skill 直接发布到方舟。连接 OpenViking 后还可使用 Memory、资源和知识挖掘。

从 [快速开始](./docs/zh/getting-started/01-quickstart.md) 启动本地控制台，或看 [生产部署](./docs/zh/guides/02-deployment.md)。已有 MA 可走 [第一次 Skill 进化](./docs/zh/getting-started/02-for-humans-ma-first-evolution.md)；自有 Agent 从 [接入协议 v2](./docs/zh/agent-integrations/01-protocol-v2.md) 开始。

仓库维护与开发验证见 [AGENTS.md](./AGENTS.md)。
