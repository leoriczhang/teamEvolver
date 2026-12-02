# Replay 与实验工作台 API

True Replay 用租户绑定的 Replay Adapter 驱动客户真实 Agent，对 Baseline 与 Candidate 两个分支执行相同任务，由 TeamEvolver 负责 Checklist 裁判、拟人化用户反馈和效率比较。概念见 [True Replay](../concepts/06-true-replay.md)。

代码入口：

- Adapter 控制面：`team_replay/api/adapters.py:create_router`
- 数据集：`team_replay/api/datasets.py:create_router`
- Replay 运行：`team_replay/api/runs.py:create_router`
- 实验工作台：`team_skills/api/workbench.py:create_router`
- 运行接口：`team_replay/hooks.py`；源码校验与加载：`team_replay/adapters/loader.py`

所有接口要求租户管理员；源码读写与测试要求服务 Root Key。

## Replay Adapter

Replay Adapter 是租户提供的 Python 文件，源码按版本保存在 PostgreSQL，绑定保存在 `adapter_bindings`（`binding_key='replay'`）。每次运行固定受理时的 revision。

### 文件要求

- 文件名匹配 `[A-Za-z0-9][A-Za-z0-9_-]*.py`，内容 1 字节到 256 KiB。
- 顶层恰好一个 `build_replay_adapter(config)` 函数，返回实现 `open(context)` 的工厂。
- 顶层字面量字典 `REPLAY_ADAPTER`：`label`（文本，≤160 字符）、`enabled`（bool，默认 true）。

```python
from team_replay.hooks import AgentObservation

REPLAY_ADAPTER = {"label": "Customer Agent", "enabled": True}


def build_replay_adapter(config):
    return CustomerFactory(config)


class CustomerFactory:
    def __init__(self, config):
        self.config = config

    def open(self, context):
        # 为本分支创建独立会话与工作区，应用 context.treatment，
        # 返回实现 send(user_message) -> AgentObservation 与 close() 的对象。
        raise NotImplementedError
```

Adapter 在 Worker 进程内执行。AST 校验只检查结构，不是沙箱，因此源码只能由 Root Key 写入。

`config` 是受理时冻结的 `replay` 模块配置，以 `SimpleNamespace` 传给工厂；可用 `vars(config)` 转成字典。接入参数放在该模块配置中，绑定接口只选择源码文件及 revision。

### 运行接口

| 对象 | 字段 / 方法 |
| --- | --- |
| `ReplayContext` | `request_id`、`runtime_type`、`treatment`（`branch` 为 `baseline` 或 `candidate`，`skill` 为该分支的 Skill bundle）、`materials`、`context_snapshot`、`timeout_seconds`、`source_session`（冻结的来源 Session）、`source_turn_num`（来源轮次，默认 1） |
| `ReplaySession` | `send(user_message) -> AgentObservation`、`close()` |
| `AgentObservation` | `response`（必填）、`messages`、`artifacts`、`metrics`、`trace_id`、`metrics_incomplete_reason` |

首轮任务和后续用户反馈都通过 `send()` 传入，Adapter 负责保持对话连续。每个分支必须使用独立会话和工作区，模型、工具、初始材料、上下文和限制保持一致，唯一差别是 treatment。无法保证隔离时抛出 `team_replay.hooks.ReplayUnsupported`。

`metrics` 只填运行时真实观测到的值（如 `tool_call_count`、`total_tokens`），缺失项记为不可用，不补零。任何轮次都不会向 Adapter 传入 Checklist 或裁判结论。

仓库提供两个逐轮传输实现，都暴露 `call_turn(request) -> result`（协议 `teamevolver.replay-turn-request.v1` / `-result.v1`，见 `team_replay/protocol.py`），Adapter 的 `send()` 可以委托给它们：

| 传输 | 位置 | 用途 |
| --- | --- | --- |
| `TurnBasedReplayAdapter` | `team_replay/adapters/__init__.py` | 调用实现逐轮协议的 HTTP 端点 |
| `MappedHttpAdapter` | `team_replay/adapters/__init__.py` | 用请求模板与响应映射调用客户自有 HTTP Agent |

传输的 API Key 从环境变量 `TEAMEVOLVER_AGENT_<PROFILE>_REPLAY_API_KEY` 读取（`<PROFILE>` 为 `auth_profile` 的大写形式）。`scripts/replay_turn_server.py` 是逐轮协议的 Agent 侧示例服务：`python scripts/replay_turn_server.py --port 8010 --api-key <secret>`，端点为 `POST /turn/<runtime_type>`。

### AgentsHub 单文件接入

上传 `team_replay/adapters/examples/agentshub.py` 并绑定 `agentshub.py`，在租户 `replay` 配置中设置：

```json
{
  "timeout_seconds": 600,
  "max_interactions": 4,
  "agentshub": {
    "backend_root": "/opt/AgentsHub/backend",
    "tenant_id": "demo",
    "agent_id": "agent-example",
    "user_id": "user-example",
    "systemd_scope": "system"
  }
}
```

每个执行 Worker 都需安装可访问的 AgentsHub backend 及其 Python 环境；`python` 可覆盖默认的 `backend_root/.venv/bin/python`，`pi_command` 可指定 Pi 启动器的绝对路径，避免依赖 Worker 的 PATH。来源 Session 的身份优先于配置默认值。Adapter 使用 AgentsHub 已安装的 Harness 与隔离工具，为每个分支仅启动一次独立 SQLite、模型 broker、systemd worker 和工作区，后续 `send()` 继续同一个 Session，`close()` 清理整个隔离进程组及临时目录。AgentsHub 无需增加 HTTP 接口。

`systemd_scope` 默认使用 user systemd；设为 `system` 时需允许执行 `sudo -n systemd-run/systemctl`，隔离 Agent 仍使用当前普通用户身份。隔离失败会停止回放。Skill bundle 的 UTF-8 文件完整注入；不能挂载的二进制 Skill 文件会报错。裁判与用户反馈由 TeamEvolver 执行。工具轨迹和 Token usage 按本轮增量返回，缺失 usage 保持不可用。

### 纯 Prompt Replay 与现有 Agent Lab

纯 Prompt 候选不需要 Skill：冻结的 ReplaySpec 使用 `subject.kind="execution"`、`subject.id=<profile_id>`，两分支使用 `treatment.kind="execution_plan"`，Skill payload 为 `{}`。Test Dataset 的 `skills=[]`、Case 的 `skill_ids=[]`；数据集的来源/metadata 绑定 `execution_profile_id` 与 `baseline_execution_plan_hash`，历史回归只选择同配置、同基线的案例。候选仍通过现有 `/api/skill-candidates/{candidate_id}/evaluate` 与评审链路受理，不创建虚假 Skill。

`team_replay/adapters/examples/agent_lab.py` 对接既有 Agent Lab 的 `agentscope-java` 运行时，声明 `request_observation="remote_attested_dispatch"`、`skill_treatment=false`，支持业务 `agent_prompt` 与 `context_fragment`。这条接入保留真实业务 Agent 引擎和多轮会话，而不以直接调用模型的 `observed_http` 参考传输代替 Agent。

远端观测边界是既有 Agent Node 同进程代理：截获 Java 实际发往模型的最终请求 bytes，原样转发 provider，再用独立 control 密钥签名。TE 逐分支核验 HMAC、nonce、冻结计划和最终 JSON；签名 RPC 参数、Prompt 模板或自报 metadata 不能替代模型请求证据。密钥通过现有凭证渠道提供，不写入执行配置或请求记录。

此契约和 Adapter 源码存在不代表目标部署已经可用；必须在已部署服务上验证基线/候选两分支的最终请求、真实回复、usage、会话隔离和发布后加载。加载能力不足、证据缺失或不匹配时仍应阻断，不能把 0 个候选当作闭环成功。原 AgentsHub Skill-only 入口保持兼容，不因此获得 Prompt 覆盖能力。

### 接口

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/replay-adapter` | 租户管理员 | 当前绑定、可用 Adapter 与 `source_editable` |
| PUT | `/api/replay-adapter` | 租户管理员 | `{"file": "customer.py", "revision": 2}` 绑定；`file` 为空串解绑；省略 revision 取最新 |
| GET | `/api/replay-adapter/code?file=customer.py` | Root Key | 读取源码；省略 `file` 读取当前绑定 |
| PUT | `/api/replay-adapter/code` | Root Key | `{"file", "code", "expected_revision"}`；新建时 `expected_revision` 为 `null`，冲突返回 409 |
| POST | `/api/replay-adapter/code/test` | Root Key | `{"file", "code", "context", "query"}`，返回 202 |

测试请求的 `context` 只允许 `runtime_type`（必填）、`skill`（对象或 null）、`materials`（数组）、`context_snapshot`（对象）、可选 `execution_plan`、`timeout_seconds`（1–120，默认 30）；`query` 为 1–32000 字符。纯 Prompt 传 `skill=null` 与完整冻结计划。测试草稿以 `test-<sha256>.py` 保存为独立 Adapter，不影响当前绑定，也不读取已发布数据。

## 数据集

数据集文档格式为 `team-replay.dataset`：

| 字段 | 说明 |
| --- | --- |
| `dataset_id`、`name`、`description` | 标识与说明 |
| `skills[]` | 关联的 Skill 集合，每项 `{"skill_id", "revision"?, "content_hash"?}`，`skill_id` 不重复 |
| `cases[]` | Replay Case：`case_id`、`query`（必填）、`skill_ids`、`checks`、`materials`、`provenance`、`replay`、`metadata` |
| `source`、`metadata` | 来源（手工或 Session 选择）与附加信息 |

Skill 实验的 Baseline 与 Candidate 必须解析出相同的 Skill 集合；实验可以替换其中一个或多个 Skill。纯 Prompt 实验没有 Skill 集合，改为冻结同一执行配置的完整组件清单、位置、依赖和非目标环境。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/datasets?search=&limit=100&offset=0` | 列表 |
| POST | `/api/datasets` | 创建（201）。传完整文档，或传 `{"name", "description", "session_ids" / "filters"}` 从 Session 生成 Case |
| GET | `/api/datasets/{dataset_id}?search=&limit=&offset=` | 详情，Case 分页最多 500 |
| PATCH | `/api/datasets/{dataset_id}` | 修改 `name`、`description`、`skills`、`cases`，可带 `expected_revision` |
| DELETE | `/api/datasets/{dataset_id}` | 删除 |
| POST | `/api/datasets/{dataset_id}/cases` | 从 Session 追加 Case |
| GET / PATCH / DELETE | `/api/datasets/{dataset_id}/cases/{case_id}` | 单个 Case |
| GET | `/api/datasets/{dataset_id}/export` | 导出文档 |
| POST | `/api/datasets/{dataset_id}/runs` | 以数据集当前 Skill 版本运行 Replay，返回 202 |
| GET | `/api/datasets/{dataset_id}/runs` | 运行列表 |
| GET | `/api/datasets/{dataset_id}/runs/{run_id}` | 运行详情 |
| GET | `/api/datasets/{dataset_id}/runs/{run_id}/cases/{case_id}` | 运行时固定的 Case |
| GET | `/api/datasets/{dataset_id}/runs/{run_id}/results/{case_id}` | 单个 Case 结果 |
| POST | `/api/datasets/{dataset_id}/runs/{run_id}/cancel` | 取消运行 |

## 回放评价配置

`GET /api/replay-evaluation` 返回当前 `replay` 模块 revision 和 `evaluation`。租户管理员以 `PUT /api/replay-evaluation` 保存：

```json
{
  "expected_revision": 1,
  "evaluation": {
    "mode": "external_agent",
    "external_agent": {
      "url": "https://evaluation.example/score",
      "secret_ref": "",
      "timeout_seconds": 60,
      "rubric": "评价业务正确性、角色一致性和回复的自然程度，并解释依据。",
      "min_score": 60,
      "min_improvement": 2
    }
  }
}
```

`mode` 为 `checklist_efficiency`（默认）或 `external_agent`。外部评分固定 0–100、高分更好；最低分和最小提升均为 0–100，默认 0，但通过仍要求正提升。超时为 1–1800 秒。凭证仅保存 Secret Ref，在 Worker 内解析为 Bearer Header；URL 不允许嵌入账号密码，配置不接受明文 Key。保存保留其余 Replay 配置，revision 冲突返回 409，缺少租户配置返回 503。切回默认模式可保留外部配置供再次选择。

外部 Agent 接收 POST JSON：`schema_version` 为 `team-replay.external-evaluation.request.v1`，`request_id` 为稳定请求标识，`case` 提供冻结任务与输入，`branches.baseline` 和 `branches.candidate` 提供真实公共消息、交互、产物和最终回复，`rubric` 为配置的评分要求。输入不包含原评分、候选编辑证据和采纳阈值。`Idempotency-Key` 使用该请求标识。外部服务须返回 JSON：

```json
{
  "baseline": {"score": 70, "reason": "任务已完成，但存在重复提问。"},
  "candidate": {"score": 85, "reason": "保留正确行为并消除了重复提问。"},
  "usage": {"input_tokens": 800, "output_tokens": 100, "total_tokens": 900}
}
```

`usage` 可省略；若返回 `request_id`，必须与请求相同。两个分支的有限数值分数与非空理由均必填。超时、非成功 HTTP 状态、非法 JSON、缺分或不匹配的请求标识均无法确定，不回退旧评价规则。返回内容不会被当作可执行指令。

外部模式按所选 Case 的分数求均分决定采纳，原效率指标继续展示；执行和实际加载检查保留。模式、规则及接口随 `skill.validate` 或 A/B Replay 任务受理冻结，历史结果不回写。界面展示逐 Case、逐数据集和整体评分，详见 [True Replay](../concepts/06-true-replay.md)。

### 业务 Agent 专属评判配置

租户内可以登记多个业务 Agent 执行配置，每个 `execution_profile` 绑定自己的 Prompt、上下文注入与评判策略。租户提供权限和数据隔离边界，业务 Agent 通过执行配置区分。控制台「Prompt 自进化」选中业务 Agent 后，可在其「业务 Agent 评判配置」中编辑策略。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/skill-evolution/execution-profiles/{profile_id}/evaluation` | 返回该业务 Agent 当前生效的评价配置、`revision`、`execution_profile_id` 和 `source` |
| PUT | `/api/skill-evolution/execution-profiles/{profile_id}/evaluation` | 租户管理员提交 `{"expected_revision", "evaluation"}` 保存独立策略或恢复继承 |

`revision` 是业务执行配置的版本。`source="profile"` 表示独立策略，`source="tenant_default"` 表示继承 `GET /api/replay-evaluation` 对应的租户默认策略。`evaluation` 对象沿用本节的评价模式、外部 Agent、适配器引用、Secret Ref 和阈值字段。保存使用 `expected_revision` 比较并交换，成功后返回新的版本和生效配置，版本冲突返回 409。

恢复继承时提交当前业务执行配置版本及 `evaluation:null`，例如 `{"expected_revision":4,"evaluation":null}`。显式保存 `mode="checklist_efficiency"` 会成为该 Agent 的独立策略。评判配置独立于业务 Prompt 的发布版本保存。

Prompt 候选验证和绑定业务执行配置的 A/B Replay，在受理时解析该 Agent 的独立策略或租户默认策略，并冻结实际生效的完整配置。Worker 根据冻结配置执行评判。之后修改配置适用于后续受理的任务。发布审阅还会核对当前生效策略与已审阅 Replay 的冻结配置是否一致。评判适配器的源码版本按租户管理，各业务 Agent 可选择不同的文件、版本与参数。

### 外部评测器适配器文件

评分 Agent 的请求、鉴权或返回格式与上述协议不同时，可以选择 Python 适配器。现有直接 HTTP 接入与默认评价方式继续可用；适配器只转换评分交互，不生成标准答案，也不更改采纳规则。

| 方法 | 路径 | 权限与作用 |
| --- | --- | --- |
| GET | `/api/replay-evaluator-adapter` | 租户管理员；列出当前租户文件的最新版本、`source_hash`、标签和启用状态 |
| GET | `/api/replay-evaluator-adapter/example` | 租户管理员；获取可修改的 HTTP 适配器示例 |
| GET | `/api/replay-evaluator-adapter/code?file=grader.py&revision=1` | Root Key；读取指定版本源码；省略 revision 取最新版本 |
| PUT | `/api/replay-evaluator-adapter/code` | Root Key；`{"file", "code", "expected_revision"}`；新建传 `null`，版本冲突返回 409 |

上传 Python 源码等同于允许它在 Worker 中执行，权限与现有 Replay 适配器相同。读取、语法检查和保存不会执行文件。租户管理员可选择已保存版本，只有服务 Root Key 可以读取或修改源码。源码与不可变版本保存在 PostgreSQL；不从本地目录扫描文件。

文件需要字面量元信息 `EVALUATOR_ADAPTER = {"label": "业务评分器", "enabled": True}`，以及同步入口 `def evaluate(request, config, *, secret="")`。`request` 是同一次真实 Replay 的冻结输入和两个分支的真实回复；`config` 提供 url、timeout_seconds、rubric 等；`secret` 仅在 Worker 内从所选 Secret Ref 解析。入口返回 `{"baseline": {"score": 数值, "reason": "依据"}, "candidate": {"score": 数值, "reason": "依据"}}`，可选 `usage` 与匹配的 `request_id`，与直接 HTTP 模式使用相同校验。

入口必须自行为外部 I/O 设置超时并限制响应体；示例已包含这些限制。需要标准答案时，可按 `case_id` 或冻结输入关联外部真实标注，不能从任一分支回复推导答案。异常或缺分显示评分不可用，不回退默认模式；运行错误不将提供方响应或凭证明文写入结果。

保存文件后，在 `evaluation.external_agent.adapter` 选择返回的完整引用 `{"file": "grader.py", "revision": 1, "source_hash": "<文件源码的64位SHA-256>"}`。`adapter` 缺失或为 `null` 时继续直接 HTTP；使用适配器时 `url` 可为空，由适配器决定是否使用。其余外部评价配置保持不变，凭证仍只能通过 `secret_ref`，不可写入源码或 URL。配置保存核对同一租户的版本、hash 和启用状态。任务受理冻结整个引用，Worker 按该版本加载源码并再次核对 hash；之后上传新版本或切换配置不会改变已受理任务，也不会复用其他版本的缓存评分。接入不同评分器只需修改适配器文件，无需修改 TE 的评分或进化代码。

## Replay 运行

`POST /api/replays/{domain}`，`domain` 为 `skill` 或 `memory`，返回 202：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `subject_id` | 是 | 被评估的 Skill 或 Memory 标识 |
| `dataset` | 是 | 内联数据集文档 |
| `baseline` / `candidate` | 是 | Skill：`{"revision", "payload"}`；Memory：`{"revision", "uri", "content"}`，两个分支 URI 必须相同 |
| `runtime` | 是 | `{"type": "<runtime_type>", ...}` |
| `options` | 否 | `concurrency`（1–2）、`timeout_seconds`（30–1800）、`max_interactions`（1–20） |

```json
{"status": "queued", "run_id": "skill:...", "job_id": "skill:...", "status_url": "/api/jobs/skill:..."}
```

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/replays/{domain}/{run_id}` | 运行状态与结果 |
| GET | `/api/replays/{domain}/{run_id}/input` | 受理时固定的 `spec`、`job` 与 `input_hash` |

Case 中的材料在受理时读取并固定。带 `Idempotency-Key` 的重复请求返回同一个 `run_id`。

## 实验工作台

实验工作台在控制台中编辑团队 Skill 并对数据集运行 Replay。Skill 读写直接作用于 PostgreSQL 中的团队 Skill 库。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/replay-lab/workspace`、`/api/replay-lab/skills` | 团队 Skill 索引 |
| GET | `/api/replay-lab/skills/{name}` | 当前版本 `SKILL.md`、文件列表与 sha256 |
| POST | `/api/replay-lab/skills/{name}/save` | `{"candidate_skill_md", "expected_sha256"}` 保存为新版本；sha 不匹配返回 409 |
| GET | `/api/replay-lab/workspace/{name}/file?path=` | 读取 bundle 文件 |
| PUT | `/api/replay-lab/workspace/{name}/file` | `{"path", "content", "expected_sha256"}` 写入文件（≤2 MiB），新文件 `expected_sha256` 为 `null` |
| GET / POST | `/api/replay-lab/datasets` | 列出（可按 `skill_id` 过滤）/ 保存数据集 |
| POST | `/api/replay-lab/datasets/{dataset_id}/clone` | 复制数据集，请求体必须为空 |
| DELETE | `/api/replay-lab/datasets/{dataset_id}` | 删除数据集 |
| POST | `/api/replay-lab/datasets/synthesize` | `{"skill_id", "session_ids"?}` 用最多 30 个 Session 合成 Case，返回 202 |
| GET | `/api/replay-lab/jobs/{job_id}/result` | 合成结果 |
| POST | `/api/replay-lab/runs` | `{"skill_id", "dataset_id", "candidate_skill_md", "candidate_files"?, "timeout_seconds"?, "max_interactions"?}`，返回 202 |
| GET | `/api/replay-lab/runs?skill_id=&limit=` | 运行历史 |
| GET | `/api/replay-lab/runs/{run_id}` | 运行详情 |

工作台运行以数据集声明的 Skill 版本作为 Baseline，以 `candidate_skill_md` 和 `candidate_files` 替换 `skill_id` 后作为 Candidate。数据集中的 `content_hash` 与版本内容不符时拒绝运行。

## 错误

| 状态 | 原因 |
| --- | --- |
| 400 | 字段缺失或多余、文件名或源码不合法、选项越界 |
| 403 | 非租户管理员，或源码接口未使用 Root Key（`service Root Key required for Python source access`） |
| 404 | Adapter、数据集、Case 或运行不存在 |
| 409 | revision / sha256 冲突 |
| 413 | 请求体超过 96 MiB |
| 503 | 租户模块配置缺失 |
