"""Persistent automatic Skill evolution dispatch."""

from __future__ import annotations

from uuid import uuid4

from team_skills.commands import enqueue_command
from team_skills.config import evidence_thresholds, load_skills_config
from team_skills.evolution.experience.sources import CURRENT_SKILL_POLICY

from .repository import EvolutionRepository, lock_key

_ACTIVE = ("queued", "running", "retry_wait", "waiting_external", "reconciling")


async def active_cycle(conn, schema):
    return await conn.fetchval(
        f"SELECT t.task_id FROM {schema}.worker_tasks t JOIN {schema}.skill_commands c "
        "ON c.tenant_id=t.tenant_id AND c.command_id=t.task_id "
        "WHERE t.kind='skill.evolve' AND t.status=ANY($1::text[]) "
        "AND c.payload->>'operation' IS NULL ORDER BY t.created_at,t.task_id LIMIT 1", list(_ACTIVE))


async def team_catalog_tick(services, *, tenant_id: str) -> dict:
    """Review changed team routing independently of Session evidence and MA ranges."""
    from .consolidation import schedule_review

    async with services.tx.tenant_tx(tenant_id) as conn:
        config = await load_skills_config(services.extras["config_repo"], conn)
        if config.get("evolution_trigger_mode") != "automatic":
            return {"state": "manual"}
        await lock_key(conn, tenant_id, "team-skill-catalog")
        return await schedule_review(conn, services, tenant_id, config)


async def experience_tick(services, *, tenant_id: str) -> dict:
    """Dispatch eligible archives independently of evolution's queue and evidence thresholds."""
    async with services.tx.tenant_tx(tenant_id) as conn:
        config = await load_skills_config(services.extras["config_repo"], conn)
        mode = config.get("experience_trigger_mode")
        if mode == "inherit":
            mode = config.get("evolution_trigger_mode")
        if mode != "automatic":
            return {"state": "manual"}
        await lock_key(conn, tenant_id, "skill-experience-schedule")
        repo = EvolutionRepository(services.tx)
        active, elapsed = await repo.automatic_experience_status(conn, _ACTIVE)
        if active:
            return {"state": "active"}
        interval = max(30, min(604800, int(config.get("experience_interval_seconds"))))
        if elapsed is not None and elapsed < interval:
            return {"state": "waiting"}
        sources = await repo.pending_experience_sessions(
            conn, limit=min(100, max(1, int(config.get("experience_max_sessions")))),
        )
        if not sources:
            return {"state": "insufficient_sessions"}
        # The catalog and Candidate scope must match the archives' MA connection.
        # Start with the newest business Session, leaving other connections for later passes.
        connection_id = sources[0].get("connection_id", "")
        sources = [source for source in sources if source.get("connection_id", "") == connection_id]
        command_id = "experience:auto:" + uuid4().hex
        command, _ = await enqueue_command(
            conn, services, tenant_id=tenant_id, command_id=command_id, kind="skill.experience",
            request={"sources": sources},
            payload={"operation": "automatic", "source_policy": CURRENT_SKILL_POLICY,
                     "sources": sources, "actor": "experience-distillation",
                     "connection_id": connection_id, "config": config.config, "config_revision": config.revision},
        )
        return {"state": "enqueued", "job_id": command["command_id"]}


async def evolution_tick(services, *, tenant_id: str) -> dict:
    """Enqueue one evolution cycle when the tenant's automatic policy is due."""
    async with services.tx.tenant_tx(tenant_id) as conn:
        config = await load_skills_config(services.extras["config_repo"], conn)
        if config.get("evolution_trigger_mode") != "automatic":
            return {"state": "manual"}
        interval = max(60, min(604800, int(config.get("evolution_interval_seconds") or 600)))
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1,0))",
            f"{tenant_id}:skill-evolution-schedule",
        )
        active = await active_cycle(conn, services.tx.pool.schema)
        if active:
            return {"state": "active"}
        now = await conn.fetchval("SELECT clock_timestamp()")
        latest = await conn.fetchval(
            f"SELECT max(created_at) FROM {services.tx.pool.schema}.skill_commands "
            "WHERE kind='skill.evolve' AND payload->>'operation' IS NULL",
        )
        if latest is not None and (now - latest).total_seconds() < interval:
            return {"state": "waiting"}
        connection_id = ""
        recall = None
        if ranges := config.get("ma_evidence_ranges"):
            from .evidence_range import range_inputs
            repo = EvolutionRepository(services.tx)
            selection = {"config": config.config, "accepted_at": now.isoformat()}
            if not await range_inputs(conn, repo, services.tx, selection, scheduling=True):
                # A single older Session must not keep a different connection's
                # ready batch for a same-name Skill from ever being selected.
                for connection_id in dict.fromkeys(rule["connection_id"] for rule in ranges):
                    if await range_inputs(conn, repo, services.tx, {**selection, "connection_id": connection_id},
                                          scheduling=True):
                        break
                else:
                    return {"state": "insufficient_sessions"}
        else:
            counts = await _legacy_counts(conn, services.tx.pool.schema)
            min_sessions, min_users = evidence_thresholds(config)
            if (
                not int(counts["sessions"] or 0)
                or (min_sessions and int(counts["sessions"] or 0) < min_sessions)
                or (int(counts["users"] or 0) < min_users
                    and int(counts["anonymous_ma_sessions"] or 0) < max(2, min_sessions))
            ):
                from .consumed_history import recall_batch
                if counts["sessions"]:
                    recall = await recall_batch(conn, EvolutionRepository(services.tx), config, tenant_id)
                if not recall:
                    return {"state": "insufficient_sessions"}
        command_id = recall[0] if recall else "evolve:auto:" + uuid4().hex
        request = {"session_ids": [], **({"history_recall": recall[1]} if recall else {})}
        command, _ = await enqueue_command(
            conn, services, tenant_id=tenant_id, command_id=command_id,
            kind="skill.evolve", request=request,
            payload={
                **request, "actor": "scheduler", "config": config.config,
                "config_revision": config.revision, "accepted_at": now.isoformat(),
                **({"connection_id": connection_id} if connection_id else {}),
            },
        )
        return {"state": "enqueued", "job_id": command["command_id"]}


async def _legacy_counts(conn, schema):
    return await conn.fetchrow(
            "SELECT count(DISTINCT CASE WHEN s.meta->>'ma_parent_session_id' IS NOT NULL "
            "THEN 'ma:'||(s.meta->>'ma_connection_id')||':'||(s.meta->>'ma_parent_session_id') "
            "WHEN s.source='conversation' THEN s.session_id "
            "WHEN s.meta->>'client_source_id' IS NOT NULL THEN 'client:'||(s.meta->>'client_source_id') "
            "ELSE s.session_id END) AS sessions,count(DISTINCT s.user_id) FILTER "
            "(WHERE s.user_id<>'' AND s.user_id NOT LIKE 'unknown.%' AND "
            "COALESCE(s.meta->>'user_attribution','') NOT IN "
            "('connection_default','identity_unavailable','channel_identity_unavailable')) AS users, "
            "count(DISTINCT (s.meta->>'ma_connection_id',s.meta->>'ma_parent_session_id')) FILTER "
            "(WHERE (s.user_id='' OR s.user_id LIKE 'unknown.%' OR s.meta->>'user_attribution' IN "
            "('connection_default','identity_unavailable','channel_identity_unavailable')) "
            "AND s.meta->>'ma_parent_session_id' IS NOT NULL AND s.meta->>'ma_connection_id' IS NOT NULL) "
            "AS anonymous_ma_sessions "
            f"FROM {schema}.sessions s WHERE (s.decision='valuable' OR "
            "(s.decision='skipped' AND s.content_ref<>'' AND s.content_hash<>'' "
            "AND s.judge->>'source'='llm' AND s.filter_audit->>'mode'='merged')) "
            "AND NOT (s.meta ? 'analysis_owner' OR s.meta ? 'analysis_pending') AND NOT EXISTS ("
            f"SELECT 1 FROM {schema}.skill_evolution_sessions e "
            "WHERE e.session_id=s.session_id AND e.content_hash=s.content_hash)"
        )
