"""History stays in PG; only the active selection travels with tenant settings."""

from datetime import datetime, timezone

from teamEvolver.tenants.registry import current_tenant_id


class PromptVersions:
    def __init__(self, tx):
        self.table = f"{tx.pool.schema}.skill_prompt_versions"

    async def detail(self, conn, stage, config):
        rows = await conn.fetch(
            f"SELECT version,name,body FROM {self.table} WHERE stage_id=$1 AND tenant_id=$2 ORDER BY version DESC",
            stage, current_tenant_id(),
        )
        versions = [dict(r) for r in rows]
        active = config.get("prompt_active", {}).get(stage, 0)
        legacy = config.get("prompt_overrides", {}).get(stage)
        if legacy and not active:
            active = 1
            if not versions:
                versions.append({"version": 1, "name": "原有自定义", "body": legacy})
        return {"active_version": active, "versions": versions}

    async def change(self, conn, tenant, stage, config, default, *, body=None, use=None, name=None):
        """Caller serializes writers using the tenant config revision, in this transaction."""
        active = config.setdefault("prompt_active", {})
        overrides = config.setdefault("prompt_overrides", {})
        if stage in overrides and stage not in active:
            await self.insert(conn, tenant, stage, 1, "原有自定义", overrides[stage])
            active[stage] = 1
        if use is not None:
            if use == 0:
                active.pop(stage, None)
                overrides.pop(stage, None)
            else:
                selected = await conn.fetchval(
                    f"SELECT body FROM {self.table} WHERE stage_id=$1 AND version=$2 AND tenant_id=$3",
                    stage, use, tenant,
                )
                if selected is None:
                    raise ValueError("unknown Prompt version")
                active[stage], overrides[stage] = use, selected
        elif body is not None and body != overrides.get(stage, default):
            number = await conn.fetchval(
                f"SELECT coalesce(max(version),0)+1 FROM {self.table} WHERE stage_id=$1 AND tenant_id=$2",
                stage, tenant,
            )
            await self.insert(conn, tenant, stage, number, name or datetime.now(timezone.utc).date().isoformat(), body)
            active[stage], overrides[stage] = number, body
        elif name:
            if not active.get(stage):
                raise ValueError("built-in Prompt cannot be renamed")
            await conn.execute(f"UPDATE {self.table} SET name=$3 WHERE stage_id=$1 AND version=$2 AND tenant_id=$4",
                               stage, active[stage], name, tenant)

    async def insert(self, conn, tenant, stage, number, name, body):
        await conn.execute(
            f"INSERT INTO {self.table}(tenant_id,stage_id,version,name,body) VALUES ($1,$2,$3,$4,$5)",
            tenant, stage, number, name, body,
        )
