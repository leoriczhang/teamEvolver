# 团队 Memory

Memory 保存事实、偏好与背景；Skill 描述可复用的做法。OpenViking 保存 Memory 内容，TE 保存聚合与变更记录。

## 个人与团队作用域

- **个人 Memory** 归当前租户内的用户，Agent 可通过 [Agent Context](../api/02-context-workspace.md) 检索、写入和删除自己的 Memory。
- **团队 Memory** 在租户内共享。启用跨用户聚合后，可提炼多位用户的共性知识；DreamCycle 可维护已有团队 Memory。团队 Memory 对普通 Agent 只读。

## 在控制台查看

连接 OpenViking 后，打开「Agent 上下文 → 记忆库」，查看租户和对应用户或团队作用域。需要比较 Memory 变更效果时，可用 Memory Replay 检查不同快照下 Agent 的表现。验证记录与 Memory 是否已更新是两个结果。
