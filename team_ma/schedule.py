"""Per-tenant MA dispatch, serialized across Worker replicas in PostgreSQL."""

from .commands import enqueue
from .discovery import LEGACY_SKILL_ID_COLLISION
from .prompt_evolution import schedule_prompt
from .repository import MARepository


async def tick(services, *, tenant_id):
    repo = MARepository(services.tx)
    async with services.tx.tenant_tx(tenant_id) as conn:
        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", f"{tenant_id}:ma-schedule")
        now = await conn.fetchval("SELECT clock_timestamp()")
        skill_config = None
        for connection in await repo.connections(conn):
            if not connection["enabled"] or connection["status"] not in {"ready", "error", "drift"}:
                continue
            errors = await repo.operation_errors(conn, connection)
            ident, config = connection["connection_id"], connection["config"]
            active_discovery = await conn.fetchval(
                f"SELECT 1 FROM {repo.schema}.worker_tasks WHERE subject_id=$1 AND kind='ma.discover' "
                "AND status IN ('queued','running','retry_wait','waiting_external','reconciling') LIMIT 1",
                ident,
            )
            discovery_error = errors.get("ma.discover", {}).get("error")
            recovering_skill_id = discovery_error == LEGACY_SKILL_ID_COLLISION
            if discovery_error:
                if not active_discovery and (recovering_skill_id or discovery_error == "ma_EnvironmentNotObserved"):
                    last = await conn.fetchval(
                        f"SELECT max(created_at) FROM {repo.schema}.ma_operations "
                        "WHERE connection_id=$1 AND kind='ma.discover'", connection["connection_id"],
                    )
                    if not last or (now - last).total_seconds() >= config["poll_interval_seconds"]:
                        await enqueue(conn, services, tenant_id=tenant_id,
                                      connection_id=ident, kind="ma.discover")
            if (discovery_error or active_discovery) and not recovering_skill_id:
                continue
            if connection["status"] != "ready" and not await repo.applied(conn, ident):
                continue
            if config.get("prompt_evolution_enabled"):
                if skill_config is None and services.extras.get("config_repo"):
                    from team_skills.config import load_skills_config

                    skill_config = await load_skills_config(services.extras["config_repo"], conn)
                if skill_config and skill_config.get("evolution_trigger_mode") == "automatic":
                    await schedule_prompt(conn, services, connection, skill_config, now)
            for kind, interval in (("ma.collect", config["poll_interval_seconds"]),
                                   ("ma.reconcile", config["sync_interval_seconds"])):
                if recovering_skill_id and kind == "ma.reconcile":
                    continue
                if (kind in errors and not errors[kind].get("retryable")
                        and not (kind == "ma.reconcile" and errors[kind].get("error") == LEGACY_SKILL_ID_COLLISION)):
                    continue
                last = await conn.fetchval(
                    f"SELECT max(created_at) FROM {repo.schema}.ma_operations WHERE connection_id=$1 AND kind=$2",
                    ident, kind,
                )
                active = await conn.fetchval(
                    f"SELECT 1 FROM {repo.schema}.worker_tasks WHERE subject_id=$1 AND kind=$2 "
                    "AND status IN ('queued','running','retry_wait','waiting_external','reconciling') LIMIT 1",
                    ident, kind,
                )
                if active or (last and (now - last).total_seconds() < interval):
                    continue
                await enqueue(conn, services, tenant_id=tenant_id, connection_id=ident, kind=kind)
