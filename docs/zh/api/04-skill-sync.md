# Skill 拉取 API

通用 Agent 在模型调用前拉取本租户团队 Skill 的完整 bundle。方舟 MA 使用 [MA 云端发布](../agent-integrations/02-managed-agents.md)。

仅开发客户端可另用绑定用户的 `tevc_`，并同时传 `X-Tenant-Id`；详见[开发 Agent 接入](../agent-integrations/04-developer-agents.md)。

## 请求

```
GET /sync/skills?user_id=<user_id>
Authorization: Bearer tevt_...
If-None-Match: "<上次的 ETag>"
```

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `user_id` | 是 | 租户内用户 ID，规则见 [协议 v2](../agent-integrations/01-protocol-v2.md#身份) |
| `If-None-Match` | 否 | 上次响应的 `ETag`，内容未变时返回 304 |

## 响应

```json
{
  "status": "ok",
  "source": "registry",
  "total": 1,
  "skills": [{
    "name": "cost-report",
    "skill_id": "...",
    "version": 3,
    "description": "...",
    "category": "general",
    "runtime_policy": {},
    "sha256": "...",
    "tree_sha256": "...",
    "files": [{"path": "SKILL.md", "content_b64": "..."}]
  }],
  "retired_skills": [{"name": "old-report", "skill_id": "...", "version": 2, "reason": "deleted"}],
  "retired_by_merge": []
}
```

响应头：

| Header | 值 |
| --- | --- |
| `ETag` | 按租户、账号、在线名称与版本、包指纹和当前撤下记录计算的 sha256 |
| `Cache-Control` | `private, no-cache` |
| `Vary` | `Authorization` |

`If-None-Match` 与当前 `ETag` 相同（或为 `*`）时返回 `304 Not Modified`，无响应体。客户端可按 `tree_sha256` 判断单个 Skill 是否变化，只重写变化的目录。

`retired_skills` 列出本租户当前已撤下的 Skill。`reason: "deleted"` 表示普通删除，`reason: "merged"` 表示归并，后者另含保留入口 `target`。同名 Skill 重新发布后，清单只返回新版本，不再下发旧撤下记录。`retired_by_merge` 保留给旧客户端，只含归并记录。

从 `te-connect` 发布号 4 起，下次全量同步（自动同步或 `te skills sync`）会清理普通删除和归并的旧副本，包括升级前已从 TE 删除的 Skill。只清理本配置有安装记录、身份匹配、版本早于撤下版本且内容未被本地修改的目录。手工安装或本地改过的目录会保留；仅从清单消失不会触发删除。可用 `te skills sync --preview` 预览。

## 错误

| 状态 | detail | 原因 |
| --- | --- | --- |
| 400 | `USER_ID_REQUIRED` / `USER_ID_INVALID` | `user_id` 缺失或非法 |
| 401 | `TENANT_TOKEN_REQUIRED` | 未使用有效租户 Key |
| 503 | `TENANT_ACCOUNT_REQUIRED` | 租户未配置 OpenViking Account |

## 示例

```bash
curl -i "http://localhost:52010/sync/skills?user_id=alice" \
  -H "Authorization: Bearer $TEAMEVOLVER_TENANT_TOKEN"
```

## CLI

```bash
teamEvolver skills --tenant demo list
teamEvolver skills --tenant demo pull --user-id alice
```

`list` 使用 `TEAMEVOLVER_ROOT_API_KEY` 调用 `GET /api/skills`。`pull` 使用 `TEAMEVOLVER_TENANT_TOKEN` 调用 `/sync/skills`，并把 bundle 写入本机可重建缓存（`skills_runtime_cache_dir`）。

团队 Skill 的发布见 [进化与发布](../concepts/02-evolution-loop.md)。
