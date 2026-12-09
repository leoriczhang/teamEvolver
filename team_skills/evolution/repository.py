"""PG commands, branch checkpoints, evidence and consumption owned by Skills."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from team_replay.fingerprints import execution_fingerprint, execution_provenance
from team_skills.library.repository import SkillLibraryError, SkillMutationConflict
from teamEvolver.storage.artifacts import ArtifactStore
from teamEvolver.storage.json_snapshots import JsonSnapshots
from teamEvolver.storage.postgres import PostgresObjectStore

INLINE_COMMAND_BYTES = 8 * 1024 * 1024
MAX_COMMAND_BYTES = 64 * 1024 * 1024
PAYLOAD_REFERENCE = "$skill_command_payload"


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def unpack(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def evidence_projection(session: dict, *, retain_user_turns: bool = False) -> dict:
    from team_skills.evolution.experience.distillation import experience_user_inputs
    from team_skills.evolution.methodology import user_turns
    from team_skills.evolution.session_processing import independent_session_id
    from team_skills.evolution.source_context import source_contract
    return {
        "session_id": session["session_id"], "content_hash": session["content_hash"],
        "user_alias": session.get("user_alias", ""),
        **{key: (value.isoformat() if hasattr(value, "isoformat") else value)
           for key in ("business_time", "ingested_at") if (value := session.get(key)) is not None},
        "_summary": str(session.get("_summary") or "")[:16000],
        "_judge_scores": session.get("_judge_scores") or {}, "_evidence_window": "historical",
        "runtime_context": session.get("runtime_context") or {},
        "execution_fingerprint": execution_fingerprint(session.get("runtime") or {}),
        "execution_provenance": execution_provenance(session),
        "_independent_session_id": independent_session_id(session),
        **({"_range_facts": session["_range_facts"]} if session.get("_range_facts") else {}),
        **({"_sop_turns": user_turns(session), "_experience_user_inputs": experience_user_inputs(session)}
           if retain_user_turns else {}),
        "_source_contract": source_contract(session),
    }


async def lock_key(conn, tenant_id: str, key: str) -> None:
    """Transaction lock also covers absence of a row; never uses a process lock."""
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", f"{tenant_id}:{key}")


class EvolutionRepository:
    def __init__(self, tx) -> None:
        self.tx = tx
        self.schema = tx.pool.schema

    async def command(self, conn, command_id: str) -> dict | None:
        row = await conn.fetchrow(
            f"SELECT * FROM {self.schema}.skill_commands WHERE command_id=$1", command_id,
        )
        if row is None:
            return None
        item = dict(row)
        item["payload"] = unpack(item["payload"])
        if PAYLOAD_REFERENCE in item["payload"]:
            reference = item["payload"][PAYLOAD_REFERENCE]
            expected_key = f"skill-commands/{item['payload_hash']}.json"
            if reference != {"key": expected_key, "sha256": item["payload_hash"]}:
                raise ValueError("skill command payload reference mismatch")
            raw = await PostgresObjectStore(self.tx, item["tenant_id"]).get(conn, expected_key)
            item["payload"] = json.loads(raw)
        item["payload"] = await JsonSnapshots(self.tx, item["tenant_id"]).hydrate(conn, item["payload"])
        if digest(item["payload"]) != item["payload_hash"]:
            raise ValueError("skill command payload hash mismatch")
        item["result"] = unpack(item["result"])
        return item

    async def accept(self, conn, *, tenant_id: str, command_id: str, kind: str,
                     request: dict, payload: dict) -> tuple[dict, bool]:
        await lock_key(conn, tenant_id, f"command:{command_id}")
        request_hash = digest(request)
        existing = await self.command(conn, command_id)
        if existing:
            if existing["request_hash"] != request_hash or existing["kind"] != kind:
                raise SkillMutationConflict("Idempotency-Key was used for a different command")
            return existing, False
        payload_hash = digest(payload)
        raw = canonical(await JsonSnapshots(self.tx, tenant_id).pack(conn, payload))
        encoded = raw.encode()
        if len(encoded) > MAX_COMMAND_BYTES:
            raise SkillLibraryError("skill command exceeds 64 MiB")
        if len(encoded) > INLINE_COMMAND_BYTES:
            key = f"skill-commands/{payload_hash}.json"
            await PostgresObjectStore(self.tx, tenant_id).put(conn, key, encoded)
            raw = canonical({PAYLOAD_REFERENCE: {"key": key, "sha256": payload_hash}})
        await conn.execute(
            f"INSERT INTO {self.schema}.skill_commands "
            "(tenant_id,command_id,kind,request_hash,payload_hash,payload) VALUES ($1,$2,$3,$4,$5,$6::jsonb)",
            tenant_id, command_id, kind, request_hash, payload_hash, raw,
        )
        return await self.command(conn, command_id), True

    async def finish(self, conn, command_id: str, result: dict) -> None:
        tenant_id = await conn.fetchval(
            f"SELECT tenant_id FROM {self.schema}.skill_commands WHERE command_id=$1", command_id,
        )
        if tenant_id is None:
            raise SkillLibraryError("skill command not found")
        result = await ArtifactStore(self.tx, tenant_id).pack_result(conn, result)
        await conn.execute(
            f"UPDATE {self.schema}.skill_commands SET result=$2::jsonb, finished_at=now() "
            "WHERE command_id=$1 AND result IS NULL", command_id, canonical(result),
        )

    async def manual_experience_jobs(self, conn, limit=20):
        rows = await conn.fetch(
            f"SELECT command_id, created_at, payload->>'target_skill' AS target_skill, "
            "payload->>'connection_id' AS connection_id, result->>'status' AS outcome, "
            "result->>'candidate_id' AS candidate_id "
            f"FROM {self.schema}.skill_commands WHERE kind='skill.experience' "
            "AND command_id NOT LIKE 'experience:auto:%' "
            "ORDER BY created_at DESC, command_id DESC LIMIT $1", limit,
        )
        return [dict(row) for row in rows]

    async def automatic_experience_status(self, conn, active):
        row = await conn.fetchrow(
            f"SELECT bool_or(t.status=ANY($1::text[])) AS active, "
            "extract(epoch FROM (now()-max(c.created_at))) AS elapsed "
            f"FROM {self.schema}.skill_commands c LEFT JOIN {self.schema}.worker_tasks t "
            "ON t.tenant_id=c.tenant_id AND t.task_id=c.command_id "
            "WHERE c.kind='skill.experience' AND c.command_id LIKE 'experience:auto:%'",
            list(active),
        )
        return row["active"], row["elapsed"]

    async def pending_experience_sessions(self, conn, *, limit):
        rows = await conn.fetch(
            "SELECT s.session_id,s.user_id,s.content_ref,s.content_hash,s.business_time,s.ingested_at,"
            "coalesce(s.meta->>'ma_connection_id','') AS connection_id, "
            "s.meta->'used_skill_versions' AS used_skill_versions, "
            "e.command_id AS previous_experience_command, missed.skills AS experience_retry_skills "
            f"FROM {self.schema}.sessions s LEFT JOIN {self.schema}.skill_experience_sessions e "
            "ON e.tenant_id=s.tenant_id AND e.session_id=s.session_id AND e.content_hash=s.content_hash "
            "LEFT JOIN LATERAL (SELECT array_agg(b.branch_key ORDER BY b.branch_key) AS skills "
            f"FROM {self.schema}.skill_evolution_branches b WHERE b.tenant_id=e.tenant_id "
            "AND b.command_id=e.command_id AND b.session_ids @> ARRAY[s.session_id] "
            "AND b.result #>> '{experience,status}'='no_eligible_sessions') missed ON e.command_id IS NOT NULL "
            "WHERE s.content_ref<>'' AND s.content_hash<>'' "
            "AND (s.decision='valuable' OR (s.decision='skipped' AND s.judge->>'source'='llm' "
            "AND s.filter_audit->>'mode'='merged')) "
            "AND (e.command_id IS NULL OR missed.skills IS NOT NULL) "
            "AND s.business_time IS NOT NULL "
            "ORDER BY s.business_time DESC,s.session_id DESC LIMIT $1", limit,
        )
        return [{k: (unpack(v) if k == "used_skill_versions" else
                     v.isoformat() if hasattr(v, "isoformat") else v)
                 for k, v in row.items() if v is not None} for row in rows]

    async def consume_experience_sessions(self, conn, *, tenant_id, command_id, sessions):
        await conn.executemany(
            f"INSERT INTO {self.schema}.skill_experience_sessions "
            "(tenant_id,session_id,content_hash,command_id) VALUES ($1,$2,$3,$4) "
            f"ON CONFLICT (tenant_id,session_id,content_hash) DO UPDATE SET command_id=EXCLUDED.command_id "
            f"WHERE {self.schema}.skill_experience_sessions.command_id=$5",
            [(tenant_id, s["session_id"], s["content_hash"], command_id, s.get("previous_experience_command"))
             for s in sessions],
        )

    async def branch(self, conn, command_id: str, key: str) -> dict | None:
        row = await conn.fetchrow(
            f"SELECT result FROM {self.schema}.skill_evolution_branches "
            "WHERE command_id=$1 AND branch_key=$2", command_id, key,
        )
        return unpack(row["result"]) if row else None

    async def branches(self, conn, command_id: str, keys: list[str]) -> dict:
        rows = await conn.fetch(
            f"SELECT branch_key,result FROM {self.schema}.skill_evolution_branches "
            "WHERE command_id=$1 AND branch_key=ANY($2::text[])", command_id, keys,
        )
        return {row["branch_key"]: unpack(row["result"]) for row in rows}

    async def experience_drafts(self, conn, limit: int = 200) -> list[dict]:
        """List notes incorporated into a Skill candidate and legacy drafts."""
        rows = await conn.fetch(
            f"SELECT b.command_id,substring(b.branch_key from 16) AS skill_name,b.result->'notes' AS notes,"
            "b.created_at,coalesce(b.result->>'connection_id',c.payload->>'connection_id') AS connection_id,"
            "CASE WHEN g.result->'experience'->>'status'='already_staged' "
            "THEN g.result->'experience'->'incorporated' END AS covered,"
            "b.result->>'requires_scope_review'='true' AS requires_scope_review,"
            "g.result->'experience'->'incorporated' AS incorporated "
            f"FROM {self.schema}.skill_evolution_branches b JOIN {self.schema}.skill_commands c "
            f"USING (tenant_id,command_id) LEFT JOIN {self.schema}.skill_evolution_branches g "
            "ON g.tenant_id=b.tenant_id AND g.command_id=b.command_id "
            "AND g.branch_key=substring(b.branch_key from 16) "
            "WHERE left(b.branch_key,15)='__experience__:' "
            "AND jsonb_typeof(b.result->'notes')='array' AND b.result->'notes'<>'[]'::jsonb "
            "UNION ALL "
            "SELECT command_id,payload->>'target_skill',result->'notes',finished_at,payload->>'connection_id',"
            "CASE WHEN result->>'status'='already_staged' THEN result->'incorporated' END,"
            "result->>'requires_scope_review'='true',result->'incorporated' "
            f"FROM {self.schema}.skill_commands WHERE kind='skill.experience' "
            "AND jsonb_typeof(result->'notes')='array' AND result->'notes'<>'[]'::jsonb "
            "ORDER BY created_at DESC, command_id DESC LIMIT $1",
            max(1, min(1000, int(limit))),
        )
        drafts = []
        for row in rows:
            name = row["skill_name"]
            covered = unpack(row["covered"]) or {}
            incorporated = unpack(row["incorporated"]) or {}
            for note in unpack(row["notes"]) or []:
                if (not name or not isinstance(note, dict) or not isinstance(note.get("markdown"), str)
                        or not isinstance(note.get("path"), str)):
                    continue
                key = digest(note["markdown"].strip())
                if row["requires_scope_review"] and key not in incorporated:
                    continue
                connection_id = row["connection_id"] or ""
                drafts.append({
                    "skill_name": name, "path": note["path"], "markdown": note["markdown"],
                    "sources": note.get("sources") or [], "command_id": row["command_id"],
                    "created_at": row["created_at"], "connection_id": connection_id,
                    "draft_id": digest([name, connection_id, note["markdown"].strip()]),
                    "covered": covered.get(key),
                })
        return drafts

    async def save_branch(self, conn, *, tenant_id: str, command_id: str, key: str,
                          session_ids: list[str], result: dict) -> None:
        await conn.execute(
            f"INSERT INTO {self.schema}.skill_evolution_branches "
            "(tenant_id,command_id,branch_key,session_ids,result) VALUES ($1,$2,$3,$4,$5::jsonb)",
            tenant_id, command_id, key, session_ids, canonical(result),
        )

    async def consumed(self, conn, sessions: list[dict]) -> set[tuple[str, str]]:
        rows = await conn.fetch(
            f"SELECT session_id,content_hash FROM {self.schema}.skill_evolution_sessions "
            "WHERE session_id=ANY($1::text[])", [s["session_id"] for s in sessions],
        )
        return {(r["session_id"], r["content_hash"]) for r in rows}

    async def range_recoverable(self, conn, sessions, rules):
        """Recover only a proven boundary-only skip, never evidence used for an existing proposal."""
        rows = await conn.fetch(
            f"SELECT e.session_id,e.content_hash,name "
            f"FROM {self.schema}.skill_evolution_sessions e JOIN {self.schema}.skill_commands c "
            "USING (tenant_id,command_id) CROSS JOIN unnest($2::text[]) AS names(name) "
            "WHERE e.session_id=ANY($1::text[]) AND (c.result->>'confirmed_ranges_applied'='true' OR EXISTS ("
            "SELECT 1 FROM jsonb_array_elements(c.result->'evolutions') g WHERE g->>'skill_name'=name "
            "AND g->>'action'='skip' AND g->'session_ids'='[]'::jsonb "
            "AND g->>'rationale'='Previous Skill Evidence archived after manual update')) "
            f"AND NOT EXISTS (SELECT 1 FROM {self.schema}.skill_evolution_branches b WHERE "
            "b.tenant_id=e.tenant_id AND b.branch_key=name AND b.result ? 'candidate_id' "
            "AND e.session_id=ANY(b.session_ids))", [s["session_id"] for s in sessions],
            sorted({r["skill_name"] for r in rules}),
        )
        return {(r["session_id"], r["content_hash"], r["name"]) for r in rows}

    async def range_receipts(self, conn, sessions):
        rows = await conn.fetch(
            f"SELECT session_id,content_hash,connection_id,skill_id FROM {self.schema}.skill_range_receipts "
            "WHERE session_id=ANY($1::text[])", [s["session_id"] for s in sessions],
        )
        return {tuple(row.values()) for row in rows}

    async def record_range_receipts(self, conn, tenant_id, command_id, descriptors):
        await conn.executemany(
            f"INSERT INTO {self.schema}.skill_range_receipts "
            "(tenant_id,session_id,content_hash,connection_id,skill_id,command_id) VALUES ($1,$2,$3,$4,$5,$6) "
            "ON CONFLICT DO NOTHING",
            [(tenant_id, d["session_id"], d["content_hash"], r["connection_id"], r["skill_id"], command_id)
             for d in descriptors for r in d.get("ma_evidence_ranges", ())],
        )

    async def consume(self, conn, *, tenant_id: str, command_id: str, sessions: list[dict]) -> None:
        await conn.executemany(
            f"INSERT INTO {self.schema}.skill_evolution_sessions "
            "(tenant_id,session_id,content_hash,command_id) VALUES ($1,$2,$3,$4) "
            "ON CONFLICT DO NOTHING",
            [(tenant_id, s["session_id"], s["content_hash"], command_id) for s in sessions],
        )

    async def evidence(self, conn, name: str, limit: int = 24, *, session_ids: list[str] | None = None) -> list[dict]:
        from team_skills.library.queries import evolution_boundary
        boundary = await evolution_boundary(conn, self.tx, name)
        rows = await conn.fetch(
            f"SELECT projection FROM {self.schema}.skill_evidence WHERE skill_name=$1 "
            "AND archived_at IS NULL AND ($3::timestamptz IS NULL OR captured_at>$3) "
            "AND ($4::text[] IS NULL OR session_id=ANY($4)) "
            "ORDER BY captured_at DESC,session_id LIMIT $2", name, min(200, max(1, limit)), boundary, session_ids,
        )
        return [unpack(r["projection"]) for r in rows]

    async def archive_evidence(self, conn, name, session_id, reason):
        await conn.execute(
            f"UPDATE {self.schema}.skill_evidence SET archived_at=clock_timestamp(),archive_reason=$3 "
            "WHERE skill_name=$1 AND session_id=$2 AND archived_at IS NULL", name, session_id, reason,
        )

    async def archive_before_boundary(self, conn, name, boundary):
        await conn.execute(
            f"UPDATE {self.schema}.skill_evidence SET archived_at=clock_timestamp(),"
            "archive_reason='Skill baseline updated' WHERE skill_name=$1 AND captured_at<=$2 "
            "AND archived_at IS NULL", name, boundary,
        )

    async def record_evidence(self, conn, *, tenant_id: str, name: str, sessions: list[dict]) -> None:
        from team_skills.evolution.session_processing import after_reset
        from team_skills.library.queries import evolution_boundary
        boundary = await evolution_boundary(conn, self.tx, name)
        projections = []
        for s in sessions:
            scoped = any(r["skill_name"] == name for r in s.get("_confirmed_ranges", ()))
            if not scoped and not after_reset(s, boundary):
                continue
            projection = evidence_projection(s, retain_user_turns=True)
            projections.append((tenant_id, name, s["session_id"], s["content_hash"], canonical(projection)))
        await conn.executemany(
            f"INSERT INTO {self.schema}.skill_evidence "
            "(tenant_id,skill_name,session_id,content_hash,projection,captured_at) "
            "VALUES ($1,$2,$3,$4,$5::jsonb,clock_timestamp()) "
            "ON CONFLICT (tenant_id,skill_name,session_id) DO NOTHING", projections,
        )

    async def history(self, conn, *, session_id: str = "", limit: int = 20) -> list[dict]:
        rows = await conn.fetch(
            f"SELECT c.command_id,c.created_at,c.finished_at,c.result FROM {self.schema}.skill_commands c "
            "WHERE c.kind='skill.evolve' AND ($1='' OR EXISTS ("
            f"SELECT 1 FROM {self.schema}.skill_evolution_branches b "
            "WHERE b.tenant_id=c.tenant_id AND b.command_id=c.command_id AND $1=ANY(b.session_ids))) "
            "ORDER BY c.created_at DESC LIMIT $2", session_id, min(200, max(1, limit)),
        )
        return [{**dict(r), "result": unpack(r["result"])} for r in rows]
