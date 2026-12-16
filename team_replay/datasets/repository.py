"""PG Dataset heads, immutable revisions, Cases and content-addressed materials."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import uuid

from teamEvolver.storage.json_snapshots import JsonSnapshots, canonical

from .._util import normalize_artifact_rel_path, stable_hash
from .case_views import MAX_MATERIAL_BYTES, case_view_sql
from .schema import CANDIDATE_SOURCE, CANDIDATE_SOURCE_KINDS, HISTORICAL_REGRESSION, normalize_document

MAX_DATASET_BYTES = 64 * 1024 * 1024
_PURPOSE_SQL = (
    "CASE WHEN r.document #>> '{source,kind}' IN ('" + "','".join(CANDIDATE_SOURCE_KINDS)
    + f"') THEN '{CANDIDATE_SOURCE}' ELSE '{HISTORICAL_REGRESSION}' END"
)
_LISTED = "NOT d.deleted AND NOT (COALESCE(r.document->'source','{}'::jsonb) ? 'superseded_by')"


class DatasetError(ValueError):
    status_code = 400


class DatasetNotFound(DatasetError):
    status_code = 404


class DatasetConflict(DatasetError):
    status_code = 409


def safe_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}", value):
        raise DatasetError("invalid resource ID")
    return value


def unpack(value):
    return json.loads(value) if isinstance(value, str) else value


async def lock(conn, tenant_id, key):
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", f"{tenant_id}:replay:{key}")


def decode_materials(files):
    if not isinstance(files, list) or len(files) > 500:
        raise DatasetError("files must contain at most 500 materials")
    result = {}
    total = 0
    for item in files:
        if not isinstance(item, dict) or set(item) - {"path", "content_b64", "sha256", "size"}:
            raise DatasetError("invalid material file")
        path = normalize_artifact_rel_path(item.get("path"))
        if path in result:
            raise DatasetError("duplicate material path")
        try:
            data = base64.b64decode(item.get("content_b64", ""), validate=True)
        except (ValueError, TypeError) as exc:
            raise DatasetError("invalid material base64") from exc
        total += len(data)
        if len(data) > 20 * 1024 * 1024 or total > 64 * 1024 * 1024:
            raise DatasetError("materials exceed size limit")
        if item.get("sha256") and item["sha256"] != hashlib.sha256(data).hexdigest():
            raise DatasetError("material hash mismatch")
        if "size" in item and item["size"] != len(data):
            raise DatasetError("material size mismatch")
        result[path] = data
    return result


class DatasetRepository:
    def __init__(self, tx) -> None:
        self.tx = tx
        self.schema = tx.pool.schema

    async def head(self, conn, dataset_id, *, include_deleted=False):
        safe_id(dataset_id)
        head = await conn.fetchrow(f"SELECT * FROM {self.schema}.datasets WHERE dataset_id=$1", dataset_id)
        if head is None or (head["deleted"] and not include_deleted):
            raise DatasetNotFound("Dataset not found")
        return head

    async def get(self, conn, dataset_id, revision=None, *, include_deleted=False):
        head = await self.head(conn, dataset_id, include_deleted=include_deleted)
        version = head["revision"] if revision is None else revision
        row = await conn.fetchrow(
            f"SELECT * FROM {self.schema}.dataset_revisions WHERE dataset_id=$1 AND revision=$2",
            dataset_id, version,
        )
        if row is None:
            raise DatasetNotFound("Dataset revision not found")
        document = await JsonSnapshots(self.tx, head["tenant_id"]).hydrate(conn, unpack(row["document"]))
        if stable_hash(document) != row["document_hash"]:
            raise DatasetError("Dataset hash mismatch")
        return {**document, "revision": version, "document_hash": row["document_hash"],
                "case_count": len(document["cases"]), "ingested_at": row["created_at"]}

    async def page(self, conn, dataset_id, *, search="", limit=100, offset=0):
        """Project the table rows without loading any archived Session snapshots."""
        head = await self.head(conn, dataset_id)
        identity = (head["tenant_id"], dataset_id, head["revision"])
        row = await conn.fetchrow(
            f"SELECT document - 'cases' AS header, jsonb_array_length(document->'cases') AS case_count,"
            f" document_hash, created_at FROM {self.schema}.dataset_revisions"
            " WHERE tenant_id=$1 AND dataset_id=$2 AND revision=$3", *identity,
        )
        if row is None:
            raise DatasetNotFound("Dataset revision not found")
        page = await conn.fetchrow(
            f"""
            WITH matches AS (
                SELECT position, payload FROM {self.schema}.dataset_cases
                WHERE tenant_id=$1 AND dataset_id=$2 AND revision=$3 AND (
                    $4='' OR strpos(lower(payload->>'query'), lower($4))>0
                    OR strpos(lower(payload#>>'{{provenance,session_id}}'), lower($4))>0
                    OR strpos(lower(payload#>>'{{provenance,trace_id}}'), lower($4))>0
                )
            ), page AS (
                SELECT position, payload FROM matches ORDER BY position LIMIT $5 OFFSET $6
            )
            SELECT (SELECT count(*) FROM matches) AS total,
                   COALESCE(jsonb_agg(jsonb_build_object(
                       'case_id', payload->'case_id', 'query', payload->'query',
                       'skill_ids', payload->'skill_ids', 'checks', payload->'checks',
                       'provenance', jsonb_strip_nulls(jsonb_build_object(
                           'session_id', payload#>'{{provenance,session_id}}',
                           'trace_id', payload#>'{{provenance,trace_id}}',
                           'timestamp', payload#>'{{provenance,timestamp}}',
                           'ingested_at', payload#>'{{provenance,ingested_at}}'
                       )),
                       'metadata', jsonb_strip_nulls(jsonb_build_object(
                           'title', payload#>'{{metadata,title}}', 'user_alias', payload#>'{{metadata,user_alias}}'
                       ))
                   ) ORDER BY position), '[]'::jsonb) AS cases FROM page
            """,
            *identity, search, min(500, max(1, limit)), max(0, offset),
        )
        archived = await self.archives(conn, dataset_id, head["revision"])
        return {**unpack(row["header"]), "revision": head["revision"], "document_hash": row["document_hash"],
                "case_count": row["case_count"], "ingested_at": row["created_at"], "total": page["total"],
                "cases": unpack(page["cases"]), "archived_cases": archived, "archived_case_count": len(archived)}

    async def case_view(self, conn, dataset_id, case_id, *, view, revision=None, index=None):
        head = await self.head(conn, dataset_id)
        version = head["revision"] if revision is None else revision
        row = await conn.fetchrow(
            f"SELECT {case_view_sql('payload', view, index_parameter='$5')} AS content"
            f" FROM {self.schema}.dataset_cases"
            " WHERE tenant_id=$1 AND dataset_id=$2 AND revision=$3 AND case_id=$4",
            head["tenant_id"], dataset_id, version, case_id, *([index] if view == "material" else []),
        )
        if row is None:
            raise DatasetNotFound("Case not found")
        return head["tenant_id"], version, unpack(row["content"])

    async def get_case(self, conn, dataset_id, case_id, *, revision=None):
        head = await self.head(conn, dataset_id)
        row = await conn.fetchrow(
            f"SELECT payload,case_hash FROM {self.schema}.dataset_cases"
            " WHERE tenant_id=$1 AND dataset_id=$2 AND revision=$3 AND case_id=$4",
            head["tenant_id"], dataset_id, head["revision"] if revision is None else revision, case_id,
        )
        if row is None:
            raise DatasetNotFound("Case not found")
        case = await JsonSnapshots(self.tx, head["tenant_id"]).hydrate(conn, unpack(row["payload"]))
        if stable_hash(case) != row["case_hash"]:
            raise DatasetError("Case hash mismatch")
        return case

    async def list(self, conn, *, search="", skill_id="", limit=100, offset=0, purpose=""):
        rows = await conn.fetch(
            f"SELECT d.dataset_id,d.revision,d.document_hash,d.name,d.description,d.created_at,d.updated_at,"
            f"jsonb_array_length(r.document->'cases') AS case_count, "
            f"({_PURPOSE_SQL}) AS purpose, r.document #>> '{{source,kind}}' AS source_kind, "
            f"(SELECT count(*) FROM {self.schema}.dataset_case_archives a "
            "WHERE a.tenant_id=d.tenant_id AND a.dataset_id=d.dataset_id AND a.revision=d.revision) "
            f"AS archived_case_count FROM {self.schema}.datasets d "
            f"JOIN {self.schema}.dataset_revisions r ON r.tenant_id=d.tenant_id "
            "AND r.dataset_id=d.dataset_id AND r.revision=d.revision "
            f"WHERE {_LISTED} AND ($1='' OR d.name ILIKE '%'||$1||'%' OR d.description ILIKE '%'||$1||'%') "
            "AND ($2='' OR r.document->'skills' @> jsonb_build_array(jsonb_build_object('skill_id',$2::text))) "
            f"AND ($5='' OR ({_PURPOSE_SQL})=$5) "
            "ORDER BY d.updated_at DESC,d.dataset_id LIMIT $3 OFFSET $4",
            search, skill_id, min(500, max(1, limit)), max(0, offset), purpose,
        )
        return [dict(row) for row in rows]

    async def count(self, conn, *, search="", purpose=""):
        return await conn.fetchval(
            f"SELECT count(*) FROM {self.schema}.datasets d JOIN {self.schema}.dataset_revisions r "
            "ON r.tenant_id=d.tenant_id AND r.dataset_id=d.dataset_id AND r.revision=d.revision "
            f"WHERE {_LISTED} AND ($1='' OR d.name ILIKE '%'||$1||'%' OR d.description ILIKE '%'||$1||'%') "
            f"AND ($2='' OR ({_PURPOSE_SQL})=$2)", search, purpose,
        )

    async def candidate_sources(self, conn, candidate_id, revision):
        rows = await conn.fetch(
            f"SELECT d.dataset_id, d.name FROM {self.schema}.datasets d "
            f"JOIN {self.schema}.dataset_revisions r ON r.tenant_id=d.tenant_id "
            "AND r.dataset_id=d.dataset_id AND r.revision=d.revision "
            f"WHERE {_LISTED} AND ({_PURPOSE_SQL})=$1 "
            "AND r.document #>> '{source,candidate_id}'=$2 AND r.document #>> '{source,revision}'=$3 "
            "ORDER BY d.created_at, d.dataset_id",
            CANDIDATE_SOURCE, candidate_id, str(revision),
        )
        return [dict(row) for row in rows]

    async def recorded_dataset_sources(self, conn):
        """Include old revisions and deleted datasets so curation is respected."""
        rows = await conn.fetch(
            "SELECT DISTINCT COALESCE(NULLIF(c.payload#>>'{provenance,native_session_id}',''),"
            "NULLIF(c.payload#>>'{provenance,source_runtime_context,source_session_id}',''),"
            "c.payload#>>'{provenance,session_id}') AS source "
            f"FROM {self.schema}.dataset_cases c JOIN {self.schema}.dataset_revisions r "
            "ON r.tenant_id=c.tenant_id AND r.dataset_id=c.dataset_id AND r.revision=c.revision "
            f"WHERE ({_PURPOSE_SQL})=$1", HISTORICAL_REGRESSION,
        )
        return {row["source"] for row in rows if row["source"]}

    async def matching_regression_cases(self, conn, *, skill_id, connection_id, excluded_sources):
        rows = await conn.fetch(
            f"SELECT d.tenant_id,d.dataset_id,d.name,d.revision,d.document_hash,c.payload AS case "
            f"FROM {self.schema}.datasets d JOIN {self.schema}.dataset_revisions r "
            "ON r.tenant_id=d.tenant_id AND r.dataset_id=d.dataset_id AND r.revision=d.revision "
            f"JOIN {self.schema}.dataset_cases c ON c.tenant_id=d.tenant_id "
            "AND c.dataset_id=d.dataset_id AND c.revision=d.revision "
            f"WHERE NOT d.deleted AND ({_PURPOSE_SQL})=$1 "
            "AND c.payload#>>'{provenance,baseline_mode}'='original_session' "
            "AND c.payload#>>'{provenance,source_runtime,connection_id}'=$2 "
            "AND NULLIF(c.payload#>>'{provenance,native_session_id}','') IS NOT NULL "
            "AND COALESCE(c.payload#>>'{provenance,session_id}','')<>ALL($3::text[]) "
            "AND COALESCE(c.payload#>>'{provenance,native_session_id}','')<>ALL($3::text[]) "
            "AND (c.payload->'skill_ids' ? $4 OR c.payload#>'{provenance,session_snapshot,used_skills}' ? $4 "
            "OR c.payload#>'{provenance,session_snapshot,meta,used_skills}' ? $4 "
            "OR c.payload#>'{provenance,session_snapshot}' ? '$session_snapshot_object') "
            f"AND NOT EXISTS (SELECT 1 FROM {self.schema}.dataset_case_archives a WHERE "
            "a.tenant_id=c.tenant_id AND a.dataset_id=c.dataset_id AND a.revision=c.revision AND a.case_id=c.case_id) "
            "ORDER BY d.updated_at DESC,d.dataset_id,c.case_id LIMIT 100",
            HISTORICAL_REGRESSION, connection_id, list(excluded_sources), skill_id,
        )
        result = []
        for row in await self._hydrate_cases(conn, rows):
            case = row["case"]
            snapshot = (case.get("provenance") or {}).get("session_snapshot") or {}
            if (skill_id in case["skill_ids"] or skill_id in (snapshot.get("used_skills") or [])
                    or skill_id in ((snapshot.get("meta") or {}).get("used_skills") or [])):
                result.append(row)
        return result

    async def historical_cases(self, conn, *, skill_id, before_dataset_id):
        from team_skills.library.queries import evolution_boundary
        boundary = await evolution_boundary(conn, self.tx, skill_id)
        rows = await conn.fetch(
            f"SELECT d.tenant_id,d.dataset_id,d.name,d.revision,d.document_hash,c.payload AS case "
            f"FROM {self.schema}.datasets d JOIN {self.schema}.dataset_revisions r "
            "ON r.tenant_id=d.tenant_id AND r.dataset_id=d.dataset_id AND r.revision=d.revision "
            f"JOIN {self.schema}.dataset_cases c ON c.tenant_id=d.tenant_id "
            "AND c.dataset_id=d.dataset_id AND c.revision=d.revision "
            "WHERE NOT d.deleted AND d.dataset_id<>$2 "
            "AND ($3::timestamptz IS NULL OR d.created_at>$3) "
            f"AND d.created_at <= (SELECT created_at FROM {self.schema}.datasets WHERE dataset_id=$2) "
            "AND r.document->'skills' @> jsonb_build_array(jsonb_build_object('skill_id',$1::text)) "
            "AND (r.document #>> '{source,kind}'='evolution' "
            "OR r.document #>> '{metadata,enabled_for_evolution}'='true') "
            "AND c.payload->'skill_ids' <@ jsonb_build_array($1::text) "
            f"AND NOT EXISTS (SELECT 1 FROM {self.schema}.dataset_case_archives a WHERE "
            "a.tenant_id=c.tenant_id AND a.dataset_id=c.dataset_id AND a.revision=c.revision AND a.case_id=c.case_id) "
            "ORDER BY d.dataset_id,c.case_id",
            skill_id, safe_id(before_dataset_id), boundary,
        )
        return await self._hydrate_cases(conn, rows)

    async def _hydrate_cases(self, conn, rows):
        stores = {}
        result = []
        for row in rows:
            store = stores.setdefault(row["tenant_id"], JsonSnapshots(self.tx, row["tenant_id"]))
            item = {key: value for key, value in dict(row).items() if key != "tenant_id"}
            item["case"] = await store.hydrate(conn, unpack(row["case"]))
            result.append(item)
        return result

    async def archive_case(self, conn, *, tenant_id, dataset_id, revision, case_id, reason, fingerprint):
        await conn.execute(
            f"INSERT INTO {self.schema}.dataset_case_archives "
            "(tenant_id,dataset_id,revision,case_id,reason,fingerprint) VALUES($1,$2,$3,$4,$5,$6::jsonb) "
            "ON CONFLICT DO NOTHING", tenant_id, dataset_id, revision, case_id, reason, json.dumps(fingerprint),
        )

    async def archive_before_boundary(self, conn, *, skill_id, boundary):
        if boundary is None:
            return
        await conn.execute(
            f"INSERT INTO {self.schema}.dataset_case_archives "
            "(tenant_id,dataset_id,revision,case_id,reason,fingerprint) "
            f"SELECT c.tenant_id,c.dataset_id,c.revision,c.case_id,'Skill baseline updated',"
            "jsonb_build_object('case_hash',c.case_hash,'skill_boundary',($2::timestamptz)::text) "
            f"FROM {self.schema}.dataset_cases c JOIN {self.schema}.datasets d "
            "ON d.tenant_id=c.tenant_id AND d.dataset_id=c.dataset_id "
            "WHERE d.created_at <= $2::timestamptz AND c.payload->'skill_ids' @> jsonb_build_array($1::text) "
            "ON CONFLICT DO NOTHING", skill_id, boundary,
        )

    async def archives(self, conn, dataset_id, revision):
        rows = await conn.fetch(
            f"SELECT case_id,archived_at,reason,fingerprint FROM {self.schema}.dataset_case_archives "
            "WHERE dataset_id=$1 AND revision=$2 ORDER BY case_id", dataset_id, revision,
        )
        return [{**dict(r), "fingerprint": unpack(r["fingerprint"])} for r in rows]

    async def save(self, conn, *, tenant_id, document, files=None, expected_revision=None):
        document = normalize_document(document, allow_empty=True)
        dataset_id = safe_id(document["dataset_id"])
        if len(document["cases"]) > 500:
            raise DatasetError("Dataset exceeds 500 Cases or 64 MiB")
        if not 1 <= len(document["name"]) <= 120 or len(document["description"]) > 2000:
            raise DatasetError("invalid Dataset name or description")
        await lock(conn, tenant_id, "dataset:" + dataset_id)
        head = await conn.fetchrow(f"SELECT * FROM {self.schema}.datasets WHERE dataset_id=$1", dataset_id)
        current = head["revision"] if head else 0
        if head and head["deleted"]:
            raise DatasetConflict("Dataset has been deleted")
        if expected_revision is None and head:
            raise DatasetConflict("expected_revision is required when updating a Dataset")
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision != current):
            raise DatasetConflict("Dataset revision changed")
        decoded = decode_materials(files) if files is not None else {}
        for case in document["cases"]:
            seen = set()
            for material in case["materials"]:
                path = normalize_artifact_rel_path(material["path"])
                if path in seen:
                    raise DatasetError("duplicate material reference")
                seen.add(path)
                if path in decoded:
                    data = decoded[path]
                    sha = hashlib.sha256(data).hexdigest()
                    if material.get("sha256") and material["sha256"] != sha:
                        raise DatasetError("material reference hash mismatch")
                    material.update(path=path, sha256=sha, size=len(data))
                    await conn.execute(
                        f"INSERT INTO {self.schema}.dataset_materials(tenant_id,sha256,content,size) "
                        "VALUES($1,$2,$3,$4) ON CONFLICT DO NOTHING", tenant_id, sha, data, len(data),
                    )
                else:
                    await self.material(conn, material)
        revision = current + 1
        now = (await conn.fetchval("SELECT clock_timestamp()")).isoformat()
        document["created_at"] = (await self.get(conn, dataset_id))["created_at"] if head else document["created_at"]
        document["updated_at"] = now
        digest = stable_hash(document)
        packed = await JsonSnapshots(self.tx, tenant_id).pack(conn, document)
        if len(canonical(packed).encode()) > MAX_DATASET_BYTES:
            raise DatasetError("Dataset exceeds 500 Cases or 64 MiB")
        await conn.execute(
            f"INSERT INTO {self.schema}.datasets(tenant_id,dataset_id,revision,name,description,document_hash) "
            "VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT(tenant_id,dataset_id) DO UPDATE SET "
            "revision=EXCLUDED.revision,name=EXCLUDED.name,description=EXCLUDED.description,"
            "document_hash=EXCLUDED.document_hash,updated_at=now()",
            tenant_id, dataset_id, revision, document["name"], document["description"], digest,
        )
        await conn.execute(
            f"INSERT INTO {self.schema}.dataset_revisions(tenant_id,dataset_id,revision,document,document_hash) "
            "VALUES($1,$2,$3,$4::jsonb,$5)", tenant_id, dataset_id, revision, canonical(packed), digest,
        )
        for position, case in enumerate(document["cases"]):
            await conn.execute(
                f"INSERT INTO {self.schema}.dataset_cases "
                "(tenant_id,dataset_id,revision,case_id,position,case_hash,payload) "
                "VALUES($1,$2,$3,$4,$5,$6,$7::jsonb)",
                tenant_id, dataset_id, revision, safe_id(case["case_id"]),
                position, stable_hash(case), canonical(packed["cases"][position]),
            )
        return await self.get(conn, dataset_id)

    async def material_bytes(self, conn, record):
        normalize_artifact_rel_path(record["path"])
        sha = record.get("sha256", "")
        row = await conn.fetchrow(f"SELECT content,size FROM {self.schema}.dataset_materials WHERE sha256=$1", sha)
        if row is None:
            raise DatasetNotFound("Dataset material unavailable")
        data = bytes(row["content"])
        if hashlib.sha256(data).hexdigest() != sha or row["size"] != len(data):
            raise DatasetError("Dataset material hash mismatch")
        if len(data) > MAX_MATERIAL_BYTES or record.get("size", len(data)) != len(data):
            raise DatasetError("Dataset material size mismatch or limit exceeded")
        return data

    async def material(self, conn, record):
        data = await self.material_bytes(conn, record)
        return {**record, "size": len(data), "content_b64": base64.b64encode(data).decode()}

    async def freeze(self, conn, dataset_id, revision=None):
        saved = await self.get(conn, dataset_id, revision)
        document = {key: value for key, value in saved.items()
                    if key not in {"revision", "document_hash", "case_count", "ingested_at"}}
        hydrated = json.loads(json.dumps(document))
        for case in hydrated["cases"]:
            case["materials"] = [await self.material(conn, item) for item in case["materials"]]
        return {"document": document, "document_hash": saved["document_hash"], "revision": saved["revision"],
                "execution_document": hydrated, "execution_hash": stable_hash(hydrated)}

    async def delete(self, conn, *, tenant_id, dataset_id):
        await lock(conn, tenant_id, "dataset:" + safe_id(dataset_id))
        await self.get(conn, dataset_id)
        await conn.execute(f"UPDATE {self.schema}.datasets SET deleted=TRUE,updated_at=now() WHERE dataset_id=$1",
                           dataset_id)

    @staticmethod
    def new_id():
        return "ds_" + uuid.uuid4().hex
