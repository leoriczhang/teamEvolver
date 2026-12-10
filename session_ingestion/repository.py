"""Tenant-scoped ingestion, stage checkpoint and formal Session persistence.

Acceptance is composed with payload metadata and Worker task writes by the
caller in a short transaction. Formal Session rows retain both business time
and database ingest time. Queries and writes touch this domain's tables only."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from teamEvolver.database.transaction import TransactionManager


def _loads(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, (dict, list)):
        return value
    return json.loads(value)


def _business_time(value):
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("business_time requires timezone")
        return parsed
    return value


class SessionIngestionRepository:
    """Persistence for ingestion records, stage results and formal Sessions."""

    def __init__(self, tx: TransactionManager) -> None:
        self._tx = tx

    @property
    def _schema(self) -> str:
        return self._tx.pool.schema

    # -- ingestion acceptance -------------------------------------------- #

    async def accept(
        self,
        conn: Any,
        *,
        tenant_id: str,
        ingestion_id: str,
        source: str,
        external_id: str = "",
        user_id: str = "",
        account_id: str = "",
        dedupe_key: str = "",
        task_id: str = "",
        adapter_id: str = "",
        adapter_revision: int = 0,
        config_revision: int = 0,
        payload_ref: str = "",
        payload_hash: str = "",
        business_time: Any = None,
    ) -> str:
        """Insert an acceptance record; dedupe on a live ``dedupe_key``.

        Returns the ``ingestion_id`` of the new record, or of the existing one
        when ``dedupe_key`` already maps to an acceptance. The caller composes
        the dedupe lookup, raw-payload artifact and ``worker_tasks`` row in one
        short transaction.
        """
        if dedupe_key:
            await conn.execute("-- te:op=ingest_lock\nSELECT pg_advisory_xact_lock(hashtextextended($1,0))",
                               f"session:{tenant_id}:{dedupe_key}")
            existing = await conn.fetchrow(
                f"-- te:op=ingest_dedupe_lookup\n"
                f"SELECT ingestion_id, task_id FROM {self._schema}.ingestions "
                "WHERE dedupe_key = $1 LIMIT 1",
                dedupe_key,
            )
            if existing is not None:
                return str(existing["ingestion_id"])
        await conn.execute(
            f"-- te:op=ingest_accept\n"
            f"INSERT INTO {self._schema}.ingestions "
            "(tenant_id, ingestion_id, source, external_id, user_id, account_id, "
            " dedupe_key, task_id, adapter_id, adapter_revision, config_revision, "
            " payload_ref, payload_hash, status, business_time) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, "
            " 'accepted', $14)",
            tenant_id,
            ingestion_id,
            source,
            external_id,
            user_id,
            account_id,
            dedupe_key,
            task_id,
            adapter_id,
            int(adapter_revision),
            int(config_revision),
            payload_ref,
            payload_hash,
            _business_time(business_time),
        )
        return ingestion_id

    async def set_status(self, conn: Any, *, ingestion_id: str, status: str) -> bool:
        updated = await conn.fetchval(
            f"-- te:op=ingest_set_status\n"
            f"UPDATE {self._schema}.ingestions SET status = $2, updated_at = now() "
            "WHERE ingestion_id = $1 RETURNING ingestion_id",
            ingestion_id,
            status,
        )
        return updated is not None

    async def get_ingestion(self, conn: Any, *, ingestion_id: str) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            f"-- te:op=ingest_get\n"
            f"SELECT tenant_id, ingestion_id, source, external_id, user_id, account_id, "
            "  dedupe_key, task_id, adapter_id, adapter_revision, config_revision, "
            "  payload_ref, payload_hash, status, business_time, received_at, updated_at "
            f"FROM {self._schema}.ingestions WHERE ingestion_id = $1",
            ingestion_id,
        )
        return dict(row) if row is not None else None

    async def push_status(self, conn: Any, *, tenant_id: str, external_id: str, user_id: str) -> list[dict]:
        rows = await conn.fetch(
            f"WITH original AS (SELECT ingestion_id FROM {self._schema}.ingestions "
            "WHERE tenant_id=$1 AND dedupe_key=$2 AND source='push' AND user_id=$3) "
            "SELECT i.ingestion_id,i.external_id,i.status,s.session_id,o.ingestion_id=i.ingestion_id AS original "
            f"FROM original o JOIN {self._schema}.ingestions i ON i.tenant_id=$1 "
            "AND (i.ingestion_id=o.ingestion_id OR i.ingestion_id LIKE o.ingestion_id||':split:%') "
            f"LEFT JOIN {self._schema}.sessions s ON s.tenant_id=i.tenant_id AND s.ingestion_id=i.ingestion_id "
            "ORDER BY original DESC,i.ingestion_id,s.session_id",
            tenant_id, f"push:{external_id}", user_id,
        )
        return [dict(row) for row in rows]

    # -- stage results ---------------------------------------------------- #

    async def record_stage(
        self,
        conn: Any,
        *,
        tenant_id: str,
        ingestion_id: str,
        stage: str,
        status: str,
        result_ref: str = "",
        detail: dict[str, Any] | None = None,
        error_code: str = "",
    ) -> None:
        """Upsert one stage result row (idempotent per (ingestion, stage)).

        Upsert (not insert) so a retried attempt that re-runs a stage overwrites
        the prior row rather than violating the PK — the worker fence guards the
        task itself, this keeps the per-stage ledger single-valued.
        """
        await conn.execute(
            f"-- te:op=stage_record\n"
            f"INSERT INTO {self._schema}.session_stage_results "
            "(tenant_id, ingestion_id, stage, status, result_ref, detail, error_code) "
            "VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7) "
            "ON CONFLICT (tenant_id, ingestion_id, stage) DO UPDATE SET "
            "  status = EXCLUDED.status, result_ref = EXCLUDED.result_ref, "
            "  detail = EXCLUDED.detail, error_code = EXCLUDED.error_code, "
            "  updated_at = now()",
            tenant_id,
            ingestion_id,
            stage,
            status,
            result_ref,
            json.dumps(detail or {}),
            error_code,
        )

    async def stage_results(self, conn: Any, *, ingestion_id: str) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            f"-- te:op=stage_list\n"
            f"SELECT stage, status, result_ref, detail, error_code, created_at, updated_at "
            f"FROM {self._schema}.session_stage_results WHERE ingestion_id = $1 "
            "ORDER BY created_at",
            ingestion_id,
        )
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["detail"] = _loads(item.get("detail"))
            out.append(item)
        return out

    async def succeeded_stages(self, conn: Any, *, ingestion_id: str) -> set[str]:
        rows = await conn.fetch(
            f"-- te:op=stage_succeeded\n"
            f"SELECT stage FROM {self._schema}.session_stage_results "
            "WHERE ingestion_id = $1 AND status = 'succeeded'",
            ingestion_id,
        )
        return {str(r["stage"]) for r in rows}

    # -- formal session (written only after mandatory stages succeed) ----- #

    async def write_session(
        self,
        conn: Any,
        *,
        tenant_id: str,
        session_id: str,
        ingestion_id: str = "",
        source: str = "",
        external_id: str = "",
        user_id: str = "",
        account_id: str = "",
        decision: str = "",
        content_ref: str = "",
        content_hash: str = "",
        judge: dict[str, Any] | None = None,
        filter_audit: dict[str, Any] | None = None,
        consumption: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
        business_time: Any = None,
    ) -> None:
        """Insert/replace the formal Session.

        Carries both ``business_time`` (upstream occurrence time) and
        ``ingested_at`` (set by the DB clock) — plan "同时保存业务
        发生时间和入库时间".
        """
        await conn.execute(
            f"-- te:op=session_write\n"
            f"INSERT INTO {self._schema}.sessions "
            "(tenant_id, session_id, ingestion_id, source, external_id, user_id, "
            " account_id, decision, content_ref, content_hash, judge, filter_audit, "
            " consumption, meta, business_time) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb, $12::jsonb, "
            " $13::jsonb, $14::jsonb, $15) "
            "ON CONFLICT (tenant_id, session_id) DO UPDATE SET "
            "  ingestion_id = EXCLUDED.ingestion_id, source = EXCLUDED.source, "
            "  user_id = EXCLUDED.user_id, account_id = EXCLUDED.account_id, "
            "  external_id = EXCLUDED.external_id, "
            "  decision = EXCLUDED.decision, content_ref = EXCLUDED.content_ref, "
            "  content_hash = EXCLUDED.content_hash, judge = EXCLUDED.judge, "
            "  filter_audit = EXCLUDED.filter_audit, consumption = EXCLUDED.consumption, "
            "  meta = EXCLUDED.meta, business_time = EXCLUDED.business_time, "
            "  ingested_at = now()",
            tenant_id,
            session_id,
            ingestion_id,
            source,
            external_id,
            user_id,
            account_id,
            decision,
            content_ref,
            content_hash,
            json.dumps(judge or {}),
            json.dumps(filter_audit or {}),
            json.dumps(consumption or {}),
            json.dumps(meta or {}),
            _business_time(business_time),
        )

    async def collapse_managed_session(self, conn, *, session_id: str, connection_id: str,
                                       parent_session_id: str) -> None:
        """Remove obsolete per-range rows after the complete MA Session is durable."""
        await conn.execute(
            f"DELETE FROM {self._schema}.sessions WHERE session_id<>$1 "
            "AND meta->>'ma_connection_id'=$2 AND meta->>'ma_parent_session_id'=$3",
            session_id, connection_id, parent_session_id,
        )

    async def managed_sessions(self, conn, *, connection_id, parent_session_id):
        rows = await conn.fetch(
            f"SELECT session_id,ingestion_id,user_id,meta,content_ref FROM {self._schema}.sessions "
            "WHERE meta->>'ma_connection_id'=$1 AND meta->>'ma_parent_session_id'=$2",
            connection_id, parent_session_id,
        )
        return [{**dict(row), "meta": _loads(row["meta"])} for row in rows]

    async def correct_submission(self, conn, *, row, user_id, meta, content_ref, content_hash):
        """CAS correction preserves business time, ingest time and stage evidence."""
        return await conn.fetchval(
            f"UPDATE {self._schema}.sessions SET user_id=$2,meta=$3::jsonb,content_ref=$4,content_hash=$5 "
            "WHERE session_id=$1 AND content_ref=$6 AND user_id=$7 AND meta=$8::jsonb RETURNING session_id",
            row["session_id"], user_id, json.dumps(meta), content_ref, content_hash,
            row["content_ref"], row["user_id"], json.dumps(row["meta"]),
        ) is not None

    async def correct_ingestion_user(self, conn, *, ingestion_id, user_id):
        await conn.execute(
            f"UPDATE {self._schema}.ingestions SET user_id=$2,updated_at=now() "
            "WHERE ingestion_id=$1 AND user_id<>$2", ingestion_id, user_id,
        )

    async def cache_list_meta(self, conn, *, row, meta):
        """Update derived metadata only if the archived source is still current."""
        return await conn.fetchval(
            f"UPDATE {self._schema}.sessions SET meta=$2::jsonb "
            "WHERE session_id=$1 AND content_ref=$3 AND content_hash=$4 AND meta=$5::jsonb "
            "RETURNING session_id",
            row["session_id"], json.dumps(meta), row["content_ref"], row["content_hash"],
            json.dumps(row["meta"]),
        ) is not None
