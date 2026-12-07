# teamEvolver 文档索引

`zh/` 与 `en/` 是当前的用户文档，两者同名同结构，随代码同步维护。阅读顺序：

1. [简介](./zh/getting-started/01-introduction.md) · [Introduction](./en/getting-started/01-introduction.md)
2. [快速开始](./zh/getting-started/02-quickstart.md) · [Quickstart](./en/getting-started/02-quickstart.md)
3. [架构](./zh/concepts/01-architecture.md) · [Architecture](./en/concepts/01-architecture.md)
4. [生产部署](./zh/guides/02-deployment.md) · [Deployment](./en/guides/02-deployment.md)
5. [API 概览](./zh/api/01-overview.md) · [API Overview](./en/api/01-overview.md)
6. [MA 接入](./zh/agent-integrations/07-managed-agents.md) · [MA Integration](./en/agent-integrations/07-managed-agents.md)

## MA：给人看（`for-humans`）

- **自己操作控制台：**[第一次用 MA：从一次返工到一次 Skill 改进](./zh/getting-started/04-for-humans-ma-first-evolution.md)。
- **让 Coding Agent 代办：**[从安装到发布：每一步该对 Agent 说什么](./for-humans/for-humans-ma-guided-dialogue.md)。含首次进化前的设置对话、独立会话门槛、多会话实例和进度入口。

## MA：给 Coding Agent 执行（`for-agents`）

- **安装和接入：**[本地部署、模型测试与 MA 接入手册](./agents/ma/for-agents-ma-local-setup.md)，含进化前读取租户策略、确认门槛、预览和受理的操作顺序。
- **接入后的 API 操作：**[自进化核心 API 与策略清单](./agents/ma/for-agents-ma-evolution-api.md)，逐步核对输入、输出和验收条件。

## 当前文档

| 目录 | 内容 |
| --- | --- |
| `zh/`、`en/` | 入门、概念、指南、Agent 接入、API、FAQ |
| `design/` | 模块实现布局说明 |
| `agents/` | Coding Agent 协作约定 |
| `schemas/` | Agent 协议 JSON Schema |
| `assets/` | 文档图片，服务以 `/docs-assets/` 提供 |
| `docs/scripts/check-docs-refs.mjs` | 引用校验脚本 |
| `coding-agent.md`、`coding-agent.en.md` | Coding Agent 接入入口 |

维护规则见 [文档维护](./zh/api/99-docs-maintenance.md)。
