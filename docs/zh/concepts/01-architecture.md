# teamEvolver 架构

teamEvolver 负责从 Agent Session 提炼证据、提出并验证改动、记录发布版本。Agent 继续使用自己的模型、工具、工作区和执行环境。

## 服务与存储

| 组件 | 职责 |
| --- | --- |
| API | 提供控制台和接入接口；长任务返回 `202` 表示已受理。 |
| Worker | 执行会话采集与分析、进化、回放和发布。 |
| PostgreSQL | 保存租户、配置、会话、任务、候选、团队 Skill 库和审计记录。 |
| OpenViking | 提供 Memory、资源和知识库能力；按需启用。 |
| MA 云端 | 已接入 MA 的 Skill 内容、版本及成员挂载以云端为准。 |

## 身份与边界

控制台用户通过成员身份进入租户。通用 Agent 以租户 Key 和 `user_id` 接入；Key 可代表该租户内的用户，应由 Agent 服务端保管。分析模型凭证、MA Key 和服务 Root Key 分别用于各自的服务。

本机可以同时运行 API 和 Worker。线上按 [生产部署](../guides/02-deployment.md) 分角色运行；处理进度以 Worker 结果和可查看的业务记录为准。
