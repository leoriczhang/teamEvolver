# teamEvolver Architecture

teamEvolver derives evidence from Agent Sessions, proposes and validates changes, and records published versions. Agents keep their own models, tools, workspaces and runtimes.

## Services and storage

| Component | Responsibility |
| --- | --- |
| API | Serves the console and integration endpoints. A `202` response means the task was accepted. |
| Worker | Collects and analyzes Sessions, runs evolution and Replay, and publishes changes. |
| PostgreSQL | Stores tenants, configuration, Sessions, jobs, Candidates, the team Skill library and audit records. |
| OpenViking | Enables Memory, resources and knowledge bases when configured. |
| MA cloud | Holds the authoritative Skill content, versions and member bindings for connected MAs. |

## Identity and boundaries

Console users access tenants through membership. A custom Agent uses a tenant key and `user_id`; keep the key on the Agent server because it can act on behalf of users in that tenant. Analysis model credentials, MA keys and the service Root Key serve distinct purposes.

Run the API and Worker together locally. In production, run separate roles as described in [Production Deployment](../guides/02-deployment.md). Check the Worker result and the resulting record to confirm completion.

Workers schedule each tenant and work type independently; collection, analysis, evolution, validation, and publishing do not share one serial queue. PostgreSQL notifies Workers after job commits or exclusive resource releases, and delayed jobs wake at their scheduled time. Notifications are hints; database scans recover missed notifications. Jobs waiting for Replay capacity return to the queue without holding a Worker execution slot.
