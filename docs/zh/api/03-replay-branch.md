# 绑定通用 Agent 的 Replay Adapter

通用 Agent 需要绑定 Replay Adapter，才能让 TE 在真实环境执行用例。方舟 MA 使用 [内置接入](../agent-integrations/02-managed-agents.md)。

## Adapter 契约

Adapter 是由运维保存的可信 Python 文件，需定义字面量字典 `REPLAY_ADAPTER`（`label` 和可选 `enabled`），以及 `build_replay_adapter(config)`。返回的工厂实现 `open(context)`；会话实现 `send(user_message) -> AgentObservation` 和 `close()`。查看 [接口定义](../../../team_replay/hooks.py) 与 [AgentsHub 示例](../../../team_replay/adapters/examples/agentshub.py)。

每个分支用独立的会话和工作区，保持同一分支多轮对话连续，并应用 `context.treatment` 指定的 Skill。完整 A/B 时保持其他运行条件一致。只返回真实观测的工具调用和 Token 数据；无法提供隔离时抛出 `ReplayUnsupported`。Checklist 与结论由 TE 处理。

## 保存、绑定与验证

| 操作 | 接口 |
| --- | --- |
| 保存可信源码（服务 Root Key） | `PUT /api/replay-adapter/code`，传 `file`、`code`、`expected_revision`，首次使用 `null`。 |
| 测试草稿（服务 Root Key） | `POST /api/replay-adapter/code/test`，传 `file`、`code`、`context` 和 `query`，再读取返回的任务状态。 |
| 绑定到目标租户（租户管理员） | `PUT /api/replay-adapter`，传 `file` 与可选 `revision`。省略版本时取最新保存版本。 |
| 确认绑定 | `GET /api/replay-adapter`。 |

完成后从 [Skills 的「实验」页签或「数据集」](../guides/03-console.md) 运行真实用例，确认分支隔离、对话连续，且能读取实际结果。
