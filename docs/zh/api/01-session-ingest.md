# 上报 Session

任务结束后调用 `POST /ingest_session`，使用当前租户 Key。`session_id` 由 Agent 指定，保持租户内唯一；重试同一次上报时沿用原 ID。

## 最小请求

```bash
curl --fail-with-body -X POST http://127.0.0.1:52010/ingest_session \
  -H "Authorization: Bearer $TEAMEVOLVER_TENANT_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{
    "schema_version": "teamevolver.agent-session.v2",
    "protocol_version": "2.0",
    "session_id": "task-001",
    "runtime": {"type": "my-agent"},
    "runtime_context": {"user_id": "alice"},
    "turns": [{"turn_num": 1, "prompt_text": "分析成本", "response_text": "成本报告已完成。"}]
  }'
```

完整字段见 [Session Schema](../../schemas/agent-session-v2.schema.json)。用于进化的真实会话应提供实际发生时间、完整交互轮次、真实使用的 Skill 及版本、工具调用和结果，以及能用于核对的材料与产物。

开发客户端可以在 `runtime_context.client_source_id` 提供同一运行时 Session 的稳定 64 位十六进制指纹。后续范围使用不同上报 ID，但独立 Session 门槛仍按原始 Session 计数。租户 Key 可以查询本租户的 `push-status`。绑定用户的客户端凭证只能查询自己的回执。

### context_usage

通过 [Agent Context](./02-context-workspace.md) 读取内容后，可在对应轮次的 `context_usage` 记录 `context_snapshot_id`、`memory_refs` 和 `skill_refs`。每条引用使用 `context_ref` 和 `operation`（`retrieved`、`injected`、`read` 或 `selected`）。引用需属于当前租户、用户及提供的快照。

## 查看结果

HTTP `202` 响应包含 `ingestion_id`、`job_id` 和 `status_url`，表示已受理。`job_id` 对应首个任务。租户管理员可在「接入中心 → Runtime 主动上报」输入原始 Session ID 和用户 ID，查看处理状态、拆分结果及归档入口。相同 ID 重试时，TE 返回已有受理记录和 `dedupe: true`。

控制台使用 `GET /api/session-intake/push-status?external_id=task-001&user_id=alice`。接口按当前租户查找已受理的主动上报，返回 `items`；`session_id` 为空表示该项还没有可打开的归档。没有匹配记录时返回 `404`。

`400` 通常表示协议、用户或内容有误；`401` 检查租户 Key；`413` 表示请求体过大（默认 32 MiB）。身份规则见 [协议 v2](../agent-integrations/01-protocol-v2.md#身份)。
