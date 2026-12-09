# 团队 Skill 库 API

MA Skill 使用云端原生内容和版本；`connection_id` 查询参数选择连接，跨连接同名时必须指定。查询返回 `skill_backend: "managed-agents"`、原生 `skill_id`、最新 `version` 和成员实际 `bound_version`。发布既有 Skill 的内容变更前先审核候选，云端发布以版本与 Agent 引用回读为准。详见 [MA API](./24-managed-agents.md)。

云端已有版本不等于 Agent 已挂载。Skill 列表的 `agents` 记录已挂载的成员，`bound_versions` 记录当前生效版本。Agent 明确固定了版本时保留该版本；省略版本时按方舟规则回读该 Skill 的最新版本。历史 Session 只保留实际记录的版本。任务结果通过 `deployment_status` 和 `bound_agents` 区分状态。新 Candidate 默认绑定所选连接入口；手工创建未挂载资源仍被允许。内容相同时复用原版本，但不会跳过成员引用核对。

非 MA 团队 Skill 库保存在 PostgreSQL：`skills` 记录当前版本，`skill_versions` 记录每个不可变版本，bundle 文件按内容寻址存储。写入在一个事务内生成新版本，所有 API 副本读取同一份数据；本机运行缓存失败不影响已提交版本。

代码入口：`team_skills/api/__init__.py:create_router`、`team_skills/library/repository.py:SkillLibraryRepository`。

Agent 拉取见 [Skill 拉取](./06-skill-sync.md)。个人 Skill（`/api/users/{user_id}/skills*`）保存在 OpenViking 个人空间，见 [控制台身份与租户权限](./20-console-rbac.md#个人-skill-与发布申请)。

## 权限与通用规则

- 读取接口要求控制台登录（租户成员）或 Root Key；写入接口要求租户管理员。
- Skill 名称只允许字母、数字、`.`、`-`、`_`。
- Bundle 上限来自租户 `skills` 模块配置：`max_bundle_files`（默认 1024）、`max_bundle_bytes`（默认 64 MiB）、`max_file_bytes`（默认 16 MiB）。超限返回 413。
- 写入接口支持 `Idempotency-Key`：相同 Key 重试返回第一次的结果，不再生成版本。
- 写入请求体上限 96 MiB。

## 读取

### GET /api/skills

```json
{
  "skill_backend": "postgres",
  "delivery_mode": "pull",
  "skills": [{"name": "cost-report", "skill_id": "...", "version": 3, "description": "...", "category": "general",
              "sha256": "...", "tree_sha256": "...", "files": [], "file_count": 2, "runtime_policy": {},
              "updated_by": "admin", "updated_at": "..."}]
}
```

### GET /api/skills/{name}

当前版本，含 `body`（正文）、`skill_md`（完整 `SKILL.md`）、`files`、`file_count`、`version`、`updated_at`。

### GET /api/skills/{name}/versions

```json
{"name": "cost-report", "skill_id": "...", "current_version": 3, "versions": [1, 2, 3],
 "history": [{"version": 3, "action": "rollback", "timestamp": "...", "tree_sha256": "...", "actor": "admin", "restored_from": 1}]}
```

`versions` 不含删除产生的墓碑版本，`history` 包含全部版本。

每条 `history` 记录包含 `provenance`：`kind` 为 `manual`（用户上传、修改、导入或回滚）、`te`（TE 候选发布）或 `unknown`（来源未记录），并提供 `source`、`actor`、`action`、`base_version`、`candidate_id` 和 `user_modified`。`publication` 分开记载内容来源、发布触发方式和回放结论；人工确认 TE 候选不改变内容来源。MA 仅使用同租户、同连接及同原生 Skill ID 的已回读确认发布回执，不能从缺少候选记录推断为用户上传。

### GET /api/skills/{name}/versions/{version}

指定版本的 `content`、`raw_md`、`files`（`path`、`sha256`、`size`）、`tree_sha256`、`is_current`，以及 `evolution`：该版本由哪个进化周期或 Candidate 产生。

同时返回该版本的 `provenance` 和完整 `history`，保留原有数字数组 `versions`。候选列表与详情返回 `base_version` 及 `baseline`（`skill_name`、`version`、`kind`；MA 基线含已保存的资源身份），记录生成时使用的 Skill 版本，不随最新版本变化；`kind: "new"` 表示新建技能没有基线。

## 写入

### POST /api/skills

创建或更新 `SKILL.md`，保留已有附件。

| 字段 | 说明 |
| --- | --- |
| `name` | 必填 |
| `skill_md` | 完整 `SKILL.md`；提供时忽略下列结构化字段 |
| `description` | 结构化编辑时必填 |
| `category` | 默认 `general` |
| `body` | 正文 |
| `base_version` | 可选；当前版本已变化返回 409 |

结构化编辑会保留现有 frontmatter 中的其他键。修改现有 Skill 时返回 `status: "candidate_created"` 和 `candidate_id`；`version` 仍是已发布版本。

### POST /api/skills/{name}/files

```json
{"files": [{"path": "scripts/run.py", "content_b64": "..."}]}
```

为新增或替换附件创建候选。路径必须是 bundle 内的安全相对路径；`SKILL.md` 只能通过 `POST /api/skills` 修改。

### DELETE /api/skills/{name}/files/{rel_path}

为删除一个附件创建候选，不能删除 `SKILL.md`。

### POST /api/skills/{name}/rollback?target_version=N

以版本 N 的内容创建候选，返回 `target_version` 和 `candidate_id`。审核发布前，当前版本不变。

### DELETE /api/skills/{name}

写入墓碑版本，Skill 从列表和 Agent 拉取中消失，历史版本保留。

## 错误

| 状态 | 原因 |
| --- | --- |
| 400 | 名称非法、字段缺失、路径不安全、base64 非法、尝试通过附件接口修改 `SKILL.md` |
| 403 | 非租户管理员 |
| 404 | Skill 或版本不存在 |
| 409 | `base_version` 冲突，或 `Idempotency-Key` 被用于不同请求 |
| 413 | Bundle 或请求体超限 |
| 503 | 租户 `skills` 模块配置缺失 |
