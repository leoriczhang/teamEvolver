# 配置 TeamEvolver

## 启动设置

API 和 Worker 启动时读取环境变量；可用 `TEAMEVOLVER_CONFIG_FILE` 指定只读 YAML。环境变量优先。修改启动设置后重启相应服务，用 `teamEvolver config show` 查看脱敏后的结果。

| 配置 | 用途 |
| --- | --- |
| `TEAMEVOLVER_PG_DSN`、`TEAMEVOLVER_PG_SCHEMA` | PostgreSQL 连接和应用 Schema；Schema 默认 `teamevolver`。示例见 [环境变量模板](../../../.env.example)。 |
| `TEAMEVOLVER_ENV`、`TEAMEVOLVER_ROLE` | 运行环境与角色；`all` 仅用于 `local`。 |
| `TEAMEVOLVER_API_HOST`、`TEAMEVOLVER_API_PORT` | API 监听地址与端口；默认 `0.0.0.0:52010`。 |
| `TEAMEVOLVER_API_TLS_CERT_FILE`、`TEAMEVOLVER_API_TLS_KEY_FILE` | 同时设置后 API 监听端口直接提供 HTTPS（不再提供 HTTP）；证书与私钥文件路径。 |
| `TEAMEVOLVER_ROOT_API_KEY`、`TEAMEVOLVER_SECRET_MASTER_KEY` | 前者用于管理 API；后者加密已保存的凭证，未设置时使用 Root Key。 |
| `TEAMEVOLVER_LLM_BASE_URL`、`TEAMEVOLVER_LLM_MODEL`、`TEAMEVOLVER_LLM_API_KEY` | 分析模型的服务默认值，可由租户模型配置覆盖。 |
| `TEAMEVOLVER_OV_ENDPOINT`、`TEAMEVOLVER_OV_API_KEY` | 使用 OpenViking 功能时配置服务地址及 Root Key。 |
| `TEAMEVOLVER_SELF_REGISTRATION_ENABLED` | 是否开放控制台自主注册；由部署方按访问策略设置。 |

## 控制台设置

- 「接入中心」管理 MA、数据源和 Runtime 上报。首次接入 MA 可在同一页测试模型、发现资源并开启自动进化。
- 「进化设置」集中配置运行策略、进化链路、阶段模型、回放与发布。自动进化、自动验证和自动发布分别配置。
- 「租户与用户」管理当前租户成员和可选的执行容量。TE 不限制租户的并发会话数或每日进化次数。平台管理员还可管理平台账号和租户。

「租户与用户 → 租户执行限制」可选填 `llm_rpm` 和 `llm_tpm`。两项是同一个租户 Worker 进程内每个模型、端点、凭据组合的滚动 60 秒预算；留空不额外限速。TPM 按文本输入估算加声明的最大输出计算，不含媒体 Token，不能替代供应商配额。模型返回 HTTP 429 时，按响应的 `Retry-After` 延迟同一组合的后续请求；其他能执行的模型不必等它。不同租户或进程共用供应商配额时，仍需上游或共享限流器统一协调。

部署或恢复数据时保留加密主密钥；密钥变化后旧凭证无法解密。租户 Key 只交给对应 Agent，不要当作模型 Key 或服务 Root Key。

## 常见问题

### 经验提炼的三种触发方式有什么区别

在目标租户打开「设置 → 进化设置 → 运行策略」，选择「经验提炼触发方式」，再点「保存运行策略」。

| 选项 | 什么时候会启动 |
| --- | --- |
| 跟随自动进化（默认） | 开启「自动 Skill 进化」时，后台按经验提炼自己的间隔检查已归档会话；关闭时，后台不再自动发起提炼。提炼不用等完整进化跑完，也不使用自动进化的间隔。 |
| 仅手动提炼 | 后台不自动发起提炼。在「Agent 上下文 → 经验库 → 从历史会话提炼」选择目标 Skill 和会话，再启动提炼。 |
| 独立定时提炼 | 后台按经验提炼间隔检查已归档会话，即使「自动 Skill 进化」关闭也会检查。有符合条件的会话才会启动。 |

两种自动提炼模式都使用页面上的「独立经验提炼间隔（秒）」，有符合条件的已归档会话才会启动。如果希望持续沉淀经验，但只在需要时手动发起完整进化，关闭「自动 Skill 进化」，选择「独立定时提炼」。

提炼出有价值的经验后，TE 将其并入对应 Skill 的待发布候选。验证和发布按各自的策略处理。
