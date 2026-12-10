# 接入外部数据源

如果会话已写入 Doris 或 Langfuse，可以使用数据源 Adapter 让 TE 定时读取并分析。方舟 MA 请走 [MA 接入](../agent-integrations/02-managed-agents.md)；能直接上报的 Agent 可用 [协议 v2](../agent-integrations/01-protocol-v2.md)。

## 绑定和验证

1. 在目标租户配置并测试分析模型。上游数据源凭证由运维注入 Worker 环境；Langfuse 拉取使用 `LANGFUSE_PULL_*`，与 TE 向 Langfuse 上报链路的配置分开。变量见 [环境变量模板](../../../.env.example)。
2. 在「设置 → 会话接入 → 数据源拉取」选择已保存的 Adapter 版本并绑定。首次使用时，可从 [Doris 模板](../../../session_ingestion/adapters/example-doris.py) 或 [Langfuse 模板](../../../session_ingestion/adapters/example-langfuse.py) 开始。填好上游连接参数，在 `SOURCE` 中启用 Adapter，再按下表保存版本。
3. 先测试连接，再用小时间窗口预览。核对会话、用户、工具调用和 Skill 后再拉取。
4. 等 Worker 完成处理，在「进化 → 会话」确认实际归档。确认后可在数据源页面设置每天的拉取时间与时区。

## 按 API 操作

先按 [管理 API 的认证约定](../api/05-operations.md#认证和任务回执) 选择目标租户。保存、读取或测试 **Python 草稿源码** 时必须用服务 Root Key；绑定和运行已保存的 Adapter 用租户管理员权限即可。

| 步骤 | 调用 | 输入和验收 |
| --- | --- | --- |
| 查看现状 | `GET /api/datasource` | 看 `available`、当前绑定的 `file` 和 `revision`；已保存版本可跳过源码步骤。 |
| 准备源码 | `GET /api/datasource/code?file=example-doris.py`；可选 `POST /api/datasource/code/test` | GET 读已保存的最新源码和版本；草稿测试传 `file`、`code`、`mode`。`validate` 同步返回结构检查结果；`health`、`preview`、`session` 返回后台任务，后两者可分别传 `filters` / `max_sessions`、`session_id`。草稿测试不改变绑定。 |
| 保存版本 | `PUT /api/datasource/code` | 传 `file`、`code`、`expected_revision`（首次为 `0`）；保存后取响应的 `revision`。`409` 时先重新读取当前版本。 |
| 绑定版本 | `PUT /api/datasource` | 传 `{"file":"example-doris.py","revision":1}`，其中版本用上一步实际返回值。省略 `revision` 则选最新版本；传 `{"file":""}` 可解绑。回读确认绑定。 |
| 测试已绑定版本 | `POST /api/datasource/test` | 无请求体。任务成功后还要核对业务结果的 `result.health.ok`。 |
| 预览 | `POST /api/datasource/sessions` | 例如 `{"filters":{"from_timestamp":"2026-12-01T09:00:00+08:00","to_timestamp":"2026-12-01T10:00:00+08:00"},"max_sessions":20}`。预览上限为 1–1000；看 `result.sessions`，此步不归档。过滤条件以当前 Adapter 为准。 |
| 正式拉取 | `POST /api/datasource/pull` | 复用已确认的过滤窗口；例如 `{"from_timestamp":"2026-12-01T09:00:00+08:00","to_timestamp":"2026-12-01T10:00:00+08:00"}`，其他条件可放入 `filters`。不传 `max_sessions`；预览上限不限制正式拉取。 |
| 保存定时规则（可选） | `GET /api/datasource/schedule` → `PUT /api/datasource/schedule` | 示例 `{"enabled":true,"time":"02:00","timezone":"Asia/Shanghai","window":"previous_day"}`。按配置时区拉取前一自然日，保存后回读 `schedule`。 |
| 按规则立即拉取（可选） | `POST /api/datasource/schedule/run` | 无请求体；立即拉取该规则对应的前一自然日。要拉任意时间范围，用正式拉取接口。 |

后台调用先跟踪返回的 `status_url`；任务 `succeeded` 后调用 `GET /api/datasource/jobs/{job_id}/result` 取业务结果。**拉取成功只表示数据源任务处理完成**；用 `GET /api/sessions/page` 查目标会话归档，再用 `GET /api/sessions/{session_id}/stages` 核对分析阶段。这里的 `session_id` 取 TE 归档 ID。

## 命令行操作

`teamEvolver datasource --help` 列出 `status`、`bind`、`test`、`list` 和 `pull`。传入 `--tenant` 选择租户。异步测试、预览和拉取返回任务 ID，结果可在 `GET /api/datasource/jobs/{job_id}/result` 查询。
