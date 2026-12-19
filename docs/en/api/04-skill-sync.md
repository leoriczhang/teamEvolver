# Skill Pull API

Custom Agents pull full team Skill bundles for their tenant before model calls. ModelArk MA uses [MA cloud publication](../agent-integrations/02-managed-agents.md).

A coding client can instead send a user-bound `tevc_` credential and `X-Tenant-Id`. See [Coding Agent Integration](../agent-integrations/04-developer-agents.md).

## Request

```
GET /sync/skills?user_id=<user_id>
Authorization: Bearer tevt_...
If-None-Match: "<previous ETag>"
```

| Parameter | Required | Description |
| --- | --- | --- |
| `user_id` | Yes | User ID within the tenant; rules in [Protocol v2](../agent-integrations/01-protocol-v2.md#identity) |
| `If-None-Match` | No | `ETag` of the previous response; returns 304 when unchanged |

## Response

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

Response headers:

| Header | Value |
| --- | --- |
| `ETag` | SHA-256 over tenant, account, live names, versions, bundle hashes and current retirements |
| `Cache-Control` | `private, no-cache` |
| `Vary` | `Authorization` |

When `If-None-Match` equals the current `ETag` (or is `*`), the response is `304 Not Modified` with no body. Clients can compare `tree_sha256` per Skill and rewrite only changed directories.

`retired_skills` lists current retirements for this tenant. `reason: "deleted"` denotes ordinary deletion; `reason: "merged"` also gives the surviving `target`. Republishing the same name replaces the retirement with the new live version. `retired_by_merge` remains available to older clients and contains merges only.

Beginning with `te-connect` release 4, the next full sync (automatic or `te skills sync`) removes ordinary deletions as well as merges, including Skills deleted before upgrading. Removal requires a matching installation receipt in the profile, an older installed version and an unchanged local tree. Unmanaged or locally edited copies stay in place. Absence alone never authorizes removal. Use `te skills sync --preview` to inspect the plan.

## Errors

| Status | detail | Cause |
| --- | --- | --- |
| 400 | `USER_ID_REQUIRED` / `USER_ID_INVALID` | `user_id` missing or invalid |
| 401 | `TENANT_TOKEN_REQUIRED` | No valid tenant key |
| 503 | `TENANT_ACCOUNT_REQUIRED` | Tenant has no OpenViking Account configured |

## Example

```bash
curl -i "http://localhost:52010/sync/skills?user_id=alice" \
  -H "Authorization: Bearer $TEAMEVOLVER_TENANT_TOKEN"
```

## CLI

```bash
teamEvolver skills --tenant demo list
teamEvolver skills --tenant demo pull --user-id alice
```

`list` calls `GET /api/skills` with `TEAMEVOLVER_ROOT_API_KEY`. `pull` calls `/sync/skills` with `TEAMEVOLVER_TENANT_TOKEN` and writes the bundles into the rebuildable local cache (`skills_runtime_cache_dir`).

See [Evolution and Publishing](../concepts/02-evolution-loop.md) for team Skill publication.
