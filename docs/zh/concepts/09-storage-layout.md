# 存储空间与目录布局

teamEvolver 的数据分为四类，归属固定：

| 存储 | 保存 | 不保存 |
| --- | --- | --- |
| PostgreSQL（默认 Schema `teamevolver`） | 全局配置、租户与成员、Secret Ref、Adapter、Session、Skill 版本链、Candidate、Evidence、Dataset、Replay、Memory 运行与检查点、Context 记录、Worker 任务、租约、用量、审计 | 外部知识制品 |
| PostgreSQL `storage_objects`（ObjectStore） | 不可变 payload、阶段结果、报告、Team Miner 水位与回执等不适合按字段查询的对象 | 领域主数据 |
| OpenViking | 个人与团队 Memory、个人 Skill、团队 Resources、Wiki、Compile Task | TeamEvolver 可变业务状态 |
| 本机目录 | 临时文件、日志、PID、可重建的 Skill 运行缓存 | 任何唯一副本 |

多副本之间只通过 PostgreSQL 协调。正式环境中 PG 或 OpenViking 故障时不回退本机目录：API 返回错误，Worker 退避重试，`/readyz` 返回 503。

## PostgreSQL

所有业务表都有 `tenant_id` 列并启用 `FORCE ROW LEVEL SECURITY`，策略为 `tenant_id = current_setting('app.tenant_id')`。`teamEvolver/database/transaction.py` 的租户事务在事务内设置该变量；运行时角色必须是 NOSUPERUSER、NOBYPASSRLS，否则 RLS 失效。

| 版本 | 内容 |
| --- | --- |
| `001_init.sql` | `tenants`、`teamevolver_config`、`tenant_configs`、`secret_refs`、`adapters`/`adapter_versions`/`adapter_bindings`、`worker_tasks`、`resource_leases`、`tenant_usage`、`artifacts`、`audit_log` |
| `002_session_ingestion.sql` | `ingestions`、`session_stage_results`、`sessions` |
| `003_skills.sql` | `skills`、`skill_versions`、`skill_blobs`、`skill_version_files`、`skill_mutations`、`skill_candidates*` |
| `004_skill_evolution.sql` | `skill_commands`、`skill_evolution_branches`、`skill_evolution_sessions`、`skill_evidence` |
| `006_experiences.sql` | `skill_experiences`、`experience_*` |
| `026_remove_legacy_experiences.sql` | 删除旧经验库表和同步任务 |
| `007_skill_transfer.sql` | `skill_transfers` |
| `009_replay.sql` | `datasets`、`dataset_revisions`、`dataset_cases`、`dataset_materials` |
| `010_memory_context.sql` | `context_*`、`memory_runs`、`memory_stages`、`memory_checkpoints`、`memory_changes` |
| `011_storage.sql` | `storage_objects` |
| `012_objects.sql` | `objects` 与租户 RLS |
| `013_console_identity.sql` | `console_users`、`tenant_memberships`、`console_*` |
| `014_tenant_module_defaults.sql` | 为已有租户补齐 5 个模块默认配置行 |
| `018_managed_agents.sql` | `ma_connections`、不可变 revision、资源绑定、Session 游标、操作、release、外部效果账本；全部 FORCE RLS |
| `024_storage_object_aliases.sql` | 历史制品引用到唯一字节对象的别名，租户 RLS 与同租户外键 |

MA 原始事件、下载 Bundle、输入材料与回放产物通过既有 PG Artifact / ObjectStore 保存。本机仅放临时文件；配置凭证保存为本租户 Secret Ref。MA 管理范围按非敏感 origin + entry 指纹全局唯一占用，其他读取仍受租户 RLS。详情见 [MA 接入](../agent-integrations/07-managed-agents.md)。

`schema_versions` 由 `teamEvolver/database/schema_runner.py` 维护。
开源版 Schema 是全新安装基线，版本号允许有空缺；只在空数据库中初始化。

### 配置

- `teamevolver_config`：单行全局配置（OpenViking 部署、团队显示名、链路追踪等），带 `revision`。
- `tenant_configs`：主键 `(tenant_id, module)`，`module` 为 `session`、`skills`、`replay`、`memory`、`miner`。创建租户时一次写入 5 行；运行时缺行直接返回 503，不回退 YAML。
- 写入都使用 `expected_revision` CAS；长任务在 `worker_tasks.config_revision` 和任务 payload 中固定配置。
- 凭证只以 Secret Ref（`sref_...`）出现在配置中，密文在 `secret_refs`，由 `TEAMEVOLVER_SECRET_MASTER_KEY` 加密。

## ObjectStore

`teamEvolver/storage/postgres.py:PostgresObjectStore` 按 `(tenant_id, key)` 存字节和 SHA-256，读取时校验 hash。常见 key：

| 前缀 | 内容 | 写入方 |
| --- | --- | --- |
| `ingest/<tenant>/<ingestion>.json` | Session 原始 payload | Session 接入 |
| `session/<hash>/<stage>/<digest>.json` | 每个分析阶段的结果 | Session Worker |
| `evidence-summary/<request-hash>.json` | 已校验覆盖完整输入的批次摘要 | Session / Skill Worker |
| `session-snapshots/<sha256>.json` | Dataset、验证任务和 Replay 历史复用的完整 Session 快照 | Skill / Replay Worker |
| `replay-artifacts/<sha256>` | 回放原文件、图片、音视频、三维模型和独立抽帧；同租户按内容去重 | MA / Replay Worker |
| Team Miner 前缀 | Compile 水位、回执、链接索引 | Team Miner |

证据批次摘要按租户隔离，键包含完整输入记录、摘要协议、模型及调用配置的 hash。并发写入保留第一个有效结果；任务重试或进程重启复用已完成批次，所有批次覆盖完成后才继续最终评分。模型或协议变更会重新生成摘要。

大于 256 KiB 的 `session_snapshot` 在上述存储边界按内容 hash 引用同租户对象，每份快照最多 64 MiB。读取时校验 key、字节数和 hash，再完整还原为各用例独立的 JSON；旧内嵌格式仍可读取，Dataset、任务与 Replay 的输入 hash 仍覆盖完整逻辑内容。对象与引用在同一事务提交，无需 Schema 迁移。

控制台「平台资产」以 `platform://` URI 只读展示这些对象，见 [平台资产与 Workspace API](../api/23-workspace-assets.md)。

`teamEvolver/storage/artifacts.py:ArtifactStore` 对制品采用不可变写入，并在读取时校验路径、字节数和 SHA-256。`storage_object_aliases` 将旧 `ma/replay/` 路径映射到去重后的对象，旧引用仍可通过 ObjectStore 读取。建立别名、验证内容和移除重复字节在同一事务内完成；目标对象受外键保护。不同租户不共享对象，回放临时 Session 清理不删除已归档产物。

维护脚本 `scripts/migrate_replay_media.py` 默认只统计指定租户的历史结果和对象；加 `--apply` 后逐事务转换，租户仍有运行中的回放或 Candidate Validation 任务时拒绝迁移。每份旧结果先验证已有校验和，再无损压缩保存到 `replay-result-backups/<sha256>.json.gz`，转换记录中的 `_media_archive` 保留原始哈希与归档引用。在线评估使用去重后的独立媒体引用，压缩备份仅用于审计；迁移不运行 Agent、不改变裁判结论。

## 租户 ↔ OpenViking 空间映射

每个租户绑定一个 OpenViking Account（`sharing_viking_account`，创建租户时默认等于 `tenant_id`）。TeamEvolver 使用单一 Root Key 访问所有 Account，空间由请求头决定：

| 请求头 | 值 |
| --- | --- |
| `X-OpenViking-Account` | 租户绑定的 Account |
| `X-OpenViking-User` | 个人空间为用户 ID；团队资源为 `sharing_viking_user`（默认 `team`） |
| `X-API-Key`、`Authorization: Bearer` | Root Key（`TEAMEVOLVER_OV_API_KEY` 或控制台保存的 Secret Ref） |
| `X-OpenViking-Role: admin` | 仅共享管理操作（如 Skill 发布到 `viking://agent/skills`） |

客户端提供的 Account 不能覆盖租户配置。Root Key 只在服务端使用，不返回给浏览器或 Agent。

### 作用域

作用域定义在 `teamEvolver/platform_docs/workspace_core.py:_scope_map`，Context 接口和「个人与团队资产」共用：

| 作用域 | OpenViking 根 URI | 普通用户可写 |
|--------|-------------------|--------------|
| `personal_memory` | `viking://user/<user>/memories` | 是 |
| `personal_skills` | `viking://resources/<root_prefix>/peers/<user>/skills` | 是 |
| `personal_resources` | `viking://user/<user>/resources` | 是 |
| `personal_workspace` | `viking://user` | 是（仅本人子树） |
| `team_memory` | `viking://resources/<shared_knowledge_prefix>` | 否，仅租户管理员 |
| `team_skills` | `viking://resources/<root_prefix>/skills` | 否，仅租户管理员 |
| `team_resources` | `viking://resources/team` | 否，仅租户管理员 |
| `team_workspace` | `viking://resources` | 否，仅租户管理员 |

| 变量 | 来源 | 默认 |
|------|------|------|
| `root_prefix` | `sharing_viking_root_prefix` | `team-skill-evolver`（数据契约常量） |
| `shared_knowledge_prefix` | `memory` 模块 `aggregation.shared_knowledge_prefix` | `shared-knowledge` |
| `user` | Agent 请求的 `user_id` 或控制台用户 ID | — |

团队 Skill 的权威版本在 PostgreSQL；`team_skills` 作用域是 OpenViking 侧的团队 Skill 目录，供 Context 检索使用。

### 目录骨架

创建租户或执行 `POST /api/sharing-config/bootstrap-dirs` 时，`teamEvolver/admin/openviking_dirs.py:ensure_openviking_dirs` 幂等创建缺失目录，已有内容不覆盖：

```text
viking://resources/team
viking://resources/<root_prefix>/{skills,peers}
viking://resources/<root_prefix>/peers/<user>/skills
viking://resources/<shared_knowledge_prefix>
viking://user/<user>/{memories,resources,skills}
```

### 其他 OpenViking 路径

| 路径 | 用途 |
| --- | --- |
| `viking://agent/skills/team-memory-okf`、`team-memory-maintenance` | Memory 聚合与维护 Skill |
| `viking://user/<merge-user>/resources/teamEvolver/staging/<run>/` | Memory 运行工作根（私有） |
| `viking://resources/agent_knowledge_workspace/input/raw_knowledge_base` | Team Miner 默认知识源 |
| `viking://resources/agent_knowledge_workspace/output/processed_knowledge` | Team Miner 默认 Wiki 输出 |
| `viking://agent/skills/llm-wiki` | Team Miner 默认 Compile Skill |

## 本机目录

| 路径 | 内容 | 可删除 |
| --- | --- | --- |
| `~/.teamEvolver/teamEvolver.log`（`TEAMEVOLVER_LOG_DIR`） | 服务日志 | 是 |
| `~/.teamEvolver/runtime/skills`（`skills_runtime_cache_dir`） | Skill 运行缓存 | 是，下次读取时重建 |
| `/tmp/te_runtime.log` | `--daemon` 默认日志 | 是 |
| PID 文件 | `teamEvolver start --daemon` 记录的进程 | 进程停止后 |

## 控制台可视化

| 页面 | 数据源 |
| --- | --- |
| 个人与团队资产 | OpenViking，按上表作用域 |
| 平台资产 | PostgreSQL ObjectStore，只读 |
| 运行状态 | `GET /api/storage/status`：连接池与后端（固定 `postgres`） |

## 代码入口

| 模块 | 路径 |
|------|------|
| 连接池与事务 | [pool.py](../../../teamEvolver/database/pool.py)、[transaction.py](../../../teamEvolver/database/transaction.py) |
| RLS | [rls.py](../../../teamEvolver/database/rls.py) |
| Schema | [schema/](../../../teamEvolver/database/schema/) |
| ObjectStore | [postgres.py](../../../teamEvolver/storage/postgres.py) |
| OpenViking 客户端 | [client.py](../../../teamEvolver/openviking/client.py) |
| 作用域 | [workspace_core.py](../../../teamEvolver/platform_docs/workspace_core.py) |
| 目录骨架 | [openviking_dirs.py](../../../teamEvolver/admin/openviking_dirs.py) |

## 相关文档

- [架构总览](./01-architecture.md)
- [Memory 体系](./04-memory.md)
- [配置参考](../guides/01-configuration.md)
