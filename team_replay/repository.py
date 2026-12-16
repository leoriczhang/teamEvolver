"""Independent PG Replay histories; immutable input and case checkpoints."""

from __future__ import annotations

import json

from teamEvolver.storage.artifacts import ArtifactStore
from teamEvolver.storage.json_snapshots import JsonSnapshots

from ._util import stable_hash
from .datasets.case_views import case_view_sql
from .datasets.repository import DatasetConflict, DatasetError, DatasetNotFound, lock, safe_id, unpack
from .policy import DISCLOSURE_POLICY

DOMAINS = {"skill", "memory", "dataset"}
MAX_REPLAY_INPUT_BYTES = 96 * 1024 * 1024


def reusable_execution(result, *, full_ab):
    from .completion import candidate_complete

    pairs = result.get("cases") or []
    if full_ab:
        # Keep a finished real pair even if one side was still awaiting the
        # judge. A candidate-only success cannot mask a failed baseline.
        returned = {"completed", "checklist_incomplete", "assessment_pending"}
        return bool(pairs) and all(
            (pair.get(branch) or {}).get("ok") is True
            and (pair.get(branch) or {}).get("status") in returned
            for pair in pairs for branch in ("baseline", "candidate")
        )
    return candidate_complete(result) or any(
        (pair.get("candidate") or {}).get("status") == "assessment_pending" for pair in pairs
    )


class ReplayRepository:
    def __init__(self, tx) -> None:
        self.tx = tx
        self.schema = tx.pool.schema

    async def preparation(self, conn, tenant_id, run_id, input_hash):
        row = await conn.fetchrow(
            f"SELECT * FROM {self.schema}.replay_preparations WHERE run_id=$1", run_id,
        )
        if row is None:
            return None
        if row["input_hash"] != input_hash:
            raise DatasetError("Replay preparation input hash mismatch")
        result = await JsonSnapshots(self.tx, tenant_id).hydrate(conn, unpack(row["result"]))
        if stable_hash(result) != row["result_hash"]:
            raise DatasetError("Replay preparation result hash mismatch")
        return result

    async def save_preparation(self, conn, *, tenant_id, run_id, input_hash, result):
        packed = await JsonSnapshots(self.tx, tenant_id).pack(conn, result)
        await conn.execute(
            f"INSERT INTO {self.schema}.replay_preparations "
            "(tenant_id,run_id,input_hash,result,result_hash) VALUES($1,$2,$3,$4::jsonb,$5) "
            "ON CONFLICT DO NOTHING",
            tenant_id, run_id, input_hash, json.dumps(packed), stable_hash(result),
        )
        return await self.preparation(conn, tenant_id, run_id, input_hash)

    def table(self, domain, suffix="runs"):
        if domain not in DOMAINS:
            raise DatasetError("invalid Replay domain")
        return f"{self.schema}.{domain}_replay_{suffix}"

    async def get(self, conn, domain, run_id):
        row = await conn.fetchrow(f"SELECT * FROM {self.table(domain)} WHERE run_id=$1", safe_id(run_id))
        if row is None:
            raise DatasetNotFound("Replay run not found")
        result = dict(row)
        result["input"] = await JsonSnapshots(self.tx, result["tenant_id"]).hydrate(
            conn, unpack(result["input"]),
        )
        result["result"] = unpack(result["result"])
        if stable_hash(result["input"]) != result["input_hash"]:
            raise DatasetError("Replay input hash mismatch")
        return result

    async def accept(self, conn, *, tenant_id, domain, run_id, subject_id, request, payload, dataset_id=""):
        safe_id(run_id)
        await lock(conn, tenant_id, "run:" + run_id)
        existing = await conn.fetchrow(f"SELECT * FROM {self.table(domain)} WHERE run_id=$1", run_id)
        if existing:
            if existing["request_hash"] != stable_hash(request):
                raise DatasetConflict("Idempotency-Key used for another Replay request")
            return await self.get(conn, domain, run_id), False
        packed = await JsonSnapshots(self.tx, tenant_id).pack(conn, payload)
        raw = json.dumps(packed, ensure_ascii=False)
        if len(raw.encode()) > MAX_REPLAY_INPUT_BYTES:
            raise DatasetError("Replay input exceeds 96 MiB")
        await conn.execute(
            f"INSERT INTO {self.table(domain)} "
            "(tenant_id,run_id,subject_id,dataset_id,request_hash,input_hash,input) "
            "VALUES($1,$2,$3,$4,$5,$6,$7::jsonb)",
            tenant_id, run_id, subject_id, dataset_id, stable_hash(request), stable_hash(payload), raw,
        )
        return await self.get(conn, domain, run_id), True

    async def dataset_case_view(self, conn, dataset_id, run_id, case_id, *, view, index=None):
        """Project one executed Case, without loading the other Cases or their materials."""
        row = await conn.fetchrow(
            f"SELECT r.tenant_id, {case_view_sql('item.payload', view, index_parameter='$4')} AS content"
            f" FROM {self.table('dataset')} r CROSS JOIN LATERAL"
            " jsonb_array_elements(r.input #> '{dataset,execution_document,cases}') AS item(payload)"
            " WHERE r.run_id=$1 AND r.dataset_id=$2 AND item.payload->>'case_id'=$3 LIMIT 1",
            safe_id(run_id), safe_id(dataset_id), case_id, *([index] if view == "material" else []),
        )
        if row is None:
            raise DatasetNotFound("Saved Case not found")
        return row["tenant_id"], unpack(row["content"])

    async def cases(self, conn, domain, run_id):
        rows = await conn.fetch(f"SELECT * FROM {self.table(domain, 'cases')} WHERE run_id=$1 ORDER BY case_id",
                                safe_id(run_id))
        results = {}
        for row in rows:
            result = unpack(row["result"])
            if stable_hash(result) != row["result_hash"]:
                raise DatasetError("Replay result hash mismatch")
            results[row["case_id"]] = result
        return results

    async def reusable_candidate_cases(self, conn, job):
        """Reuse only matching Candidate revision, materials, scope and execution."""
        full_ab = job.get("validation_method", "full_ab") == "full_ab"
        rows = await conn.fetch(
            f"SELECT run_id FROM {self.table('skill')} WHERE subject_id=$1 "
            "ORDER BY created_at DESC LIMIT 30", job["skill_ids"][0],
        )
        reusable = {}
        for row in rows:
            run = await self.get(conn, "skill", row["run_id"])
            previous = run["input"].get("job") or {}
            if full_ab and previous.get("validation_method", "full_ab") != "full_ab":
                continue
            if any(previous.get(k) != job.get(k) for k in (
                "job_id", "candidate_revision", "candidate_skill", "current_skill",
                "replay_config", "replay_adapter", "ma_records", "replay_prompt_hashes",
            )):
                continue
            old_cases = {c["case_id"]: c for c in previous.get("replay_cases") or []}
            matching = {c["case_id"] for c in job.get("replay_cases") or []
                        if old_cases.get(c["case_id"]) == c}
            if not matching:
                continue
            for case_id, result in (await self.cases(conn, "skill", row["run_id"])).items():
                branches = ("baseline", "candidate") if full_ab else ("candidate",)
                if (case_id in matching and case_id not in reusable and reusable_execution(result, full_ab=full_ab)
                        and all((pair.get(branch) or {}).get("disclosure_policy") == DISCLOSURE_POLICY
                                for pair in result["cases"] for branch in branches)):
                    reusable[case_id] = {**result, "reused_from": row["run_id"]}
        return reusable

    async def progress(self, conn, domain, run_id):
        """Count checkpoints without loading full Agent trajectories."""
        row = await conn.fetchrow(
            f"SELECT count(*) AS completed, count(*) FILTER (WHERE "
            "result #>> '{cases,0,baseline,completed}' = 'true' AND "
            "result #>> '{cases,0,candidate,completed}' = 'true') AS succeeded, "
            "count(*) FILTER (WHERE result #>> '{cases,0,candidate,completed}' = 'true') AS candidate_completed "
            f"FROM {self.table(domain, 'cases')} WHERE run_id=$1 "
            "AND result->>'status' IS DISTINCT FROM 'historical_waiting'",
            safe_id(run_id),
        )
        completed, succeeded = int(row["completed"]), int(row["succeeded"])
        return {"completed": completed, "succeeded": succeeded, "failed": completed - succeeded,
                "candidate_completed": int(row["candidate_completed"])}

    async def activity(self, conn, domain, run_id):
        """Poll counts and names without hydrating inputs, assets or trajectories."""
        row = await conn.fetchrow(
            "SELECT COALESCE(NULLIF(input #>> '{dataset,document,name}',''), NULLIF(subject_id,'')) AS subject,"
            " result->>'status' AS outcome,"
            " jsonb_array_length(COALESCE(NULLIF(input #> '{job,replay_cases}','null'::jsonb),"
            " NULLIF(input #> '{spec,dataset,cases}','null'::jsonb), input #> '{dataset,document,cases}')) AS total"
            f" FROM {self.table(domain)} WHERE run_id=$1",
            run_id,
        )
        if row is None:
            return {}
        counts = await self.progress(conn, domain, run_id) if row["total"] else {}
        return {"subject": row["subject"], "outcome": row["outcome"], "total": row["total"],
                "completed": counts.get("completed")}

    async def activity_events(self, conn, domain, run_id, limit, before_at=None, before_id=""):
        rows = await conn.fetch(
            "SELECT case_id AS id, created_at AS at,"
            " COALESCE(result #>> '{cases,0,candidate,status}', result->>'status') AS outcome,"
            " result->>'status' AS stage, result->>'verdict' AS verdict"
            f" FROM {self.table(domain, 'cases')} WHERE run_id=$1"
            " AND ($3::timestamptz IS NULL OR (created_at,'case:' || case_id) < ($3,$4::text))"
            " ORDER BY created_at DESC, case_id DESC LIMIT $2",
            safe_id(run_id), limit, before_at, before_id,
        )
        return [dict(row) for row in rows]

    async def save_case(self, conn, *, tenant_id, domain, run_id, case, result):
        result = await ArtifactStore(self.tx, tenant_id).pack_result(conn, result)
        table = self.table(domain, "cases")
        resumable = "('assessment_pending','execution_incomplete')" if domain == "skill" else "('assessment_pending')"
        await conn.execute(
            f"INSERT INTO {table} "
            "(tenant_id,run_id,case_id,input_hash,result,result_hash) VALUES($1,$2,$3,$4,$5::jsonb,$6) "
            "ON CONFLICT (tenant_id,run_id,case_id) DO UPDATE SET "
            "result=EXCLUDED.result,result_hash=EXCLUDED.result_hash "
            f"WHERE {table}.input_hash=EXCLUDED.input_hash AND "
            f"({table}.result->>'status'='historical_waiting' OR "
            f"{table}.result #>> '{{cases,0,candidate,status}}' IN {resumable} OR "
            f"{table}.result #>> '{{cases,0,baseline,status}}' IN {resumable})",
            tenant_id, run_id, safe_id(case["case_id"]), stable_hash(case), json.dumps(result), stable_hash(result),
        )

    async def finish(self, conn, domain, run_id, result):
        tenant_id = await conn.fetchval(f"SELECT tenant_id FROM {self.table(domain)} WHERE run_id=$1", run_id)
        if tenant_id is None:
            raise DatasetNotFound("Replay run not found")
        result = await ArtifactStore(self.tx, tenant_id).pack_result(conn, result)
        await conn.execute(
            f"UPDATE {self.table(domain)} SET result=$2::jsonb,finished_at=now() WHERE run_id=$1 AND result IS NULL",
            run_id, json.dumps(result),
        )

    async def list(self, conn, domain, *, subject_id="", dataset_id="", limit=100, offset=0):
        rows = await conn.fetch(
            f"SELECT run_id FROM {self.table(domain)} WHERE ($1='' OR subject_id=$1) AND ($2='' OR dataset_id=$2) "
            "ORDER BY created_at DESC,run_id LIMIT $3 OFFSET $4",
            subject_id, dataset_id, min(500, max(1, limit)), max(0, offset),
        )
        return [await self.get(conn, domain, row["run_id"]) for row in rows]

    async def summaries(self, conn, domain, *, subject_id="", limit=100):
        """List metadata without hydrating Session inputs or Agent trajectories."""
        rows = await conn.fetch(
            f"SELECT run_id,subject_id,dataset_id,created_at,finished_at,"
            "CASE WHEN pg_column_size(input)<=65536 THEN input #>> '{dataset,document,name}' END AS dataset_name,"
            "CASE WHEN pg_column_size(input)<=65536 THEN COALESCE(input #> '{spec,metadata,skill_versions}',"
            "CASE WHEN input #>> '{job,baseline_ref,revision}' IS NOT NULL THEN "
            "jsonb_build_object(subject_id,input #> '{job,baseline_ref,revision}') END) END AS skill_versions,"
            "CASE WHEN pg_column_size(result)<=65536 THEN "
            "jsonb_build_object('verdict',COALESCE(result->'verdict',result #> '{replay,verdict}'),"
            "'reason',COALESCE(result->'reason',result #> '{replay,reason}'),"
            "'efficiency',COALESCE(result->'efficiency',result #> '{replay,efficiency}')) END AS result_summary "
            f"FROM {self.table(domain)} WHERE ($1='' OR subject_id=$1) "
            "ORDER BY created_at DESC,run_id LIMIT $2",
            subject_id, min(100, max(1, limit)),
        )
        return [{**dict(row), "skill_versions": unpack(row["skill_versions"]) or {},
                 "result_summary": unpack(row["result_summary"])} for row in rows]

    async def count(self, conn, domain, *, dataset_id=""):
        return await conn.fetchval(f"SELECT count(*) FROM {self.table(domain)} WHERE ($1='' OR dataset_id=$1)",
                                   dataset_id)

    async def skill_history(self, conn, *, limit, offset, start=None, end=None, candidate_id=""):
        rows = await conn.fetch(
            f"SELECT run_id,subject_id,created_at,finished_at,"
            "input #> '{spec,metadata,candidate_revisions}' AS revisions,"
            "input #> '{spec,subject,ids}' AS skill_ids,"
            "input #>> '{spec,branches,candidate,revision}' AS treatment,"
            "input #> '{job,candidate_revision}' AS candidate_revision,"
            "input #>> '{job,job_id}' AS candidate_id,"
            "input #>> '{spec,dataset,cases,0,metadata,name}' AS case_name,"
            "COALESCE(result->>'verdict',result #>> '{replay,verdict}') AS verdict,"
            "result->>'status' AS result_status "
            f"FROM {self.table('skill')} WHERE ($3::timestamptz IS NULL OR"
            " (created_at >= $3 AND created_at < $4) OR (finished_at >= $3 AND finished_at < $4))"
            " AND ($5::text = '' OR input #>> '{job,job_id}' = $5 OR"
            " jsonb_path_exists(input #> '{spec,metadata,candidate_revisions}',"
            " '$.* ? (@.id == $id)', jsonb_build_object('id', $5::text), true))"
            " ORDER BY created_at DESC,run_id LIMIT $1 OFFSET $2",
            limit, offset, start, end, candidate_id,
        )
        return [{**dict(row), **{key: unpack(row[key]) for key in ("revisions", "skill_ids", "candidate_revision")}}
                for row in rows]

    async def daily_skill_runs(self, conn, *, start, end, limit, offset):
        return await conn.fetch(
            f"SELECT run_id FROM {self.table('skill')} "
            "WHERE finished_at >= $1 AND finished_at < $2 "
            "AND COALESCE(result #>> '{replay,status}',result->>'status')='evaluated' "
            "ORDER BY finished_at DESC,run_id LIMIT $3 OFFSET $4",
            start, end, limit, offset,
        )

    async def publication_evidence(self, conn, *, name, candidate_id, revision, tree, cutoff):
        """Read only replay summaries pinned to the published Skill package."""
        if not tree or cutoff is None:
            return []
        rows = await conn.fetch(
            "SELECT r.run_id,r.finished_at,CASE WHEN r.finished_at <= $5 THEN "
            " COALESCE(r.result #>> '{replay,status}',r.result->>'status') "
            " WHEN w.updated_at <= $5 AND w.status IN ('failed','cancelled') THEN w.status "
            " ELSE 'unfinished' END AS status,"
            " COALESCE(r.result #> '{replay,checklist,candidate}',r.result #> '{checklist,candidate}') AS checklist,"
            " EXISTS (SELECT 1 FROM jsonb_array_elements("
            " COALESCE(NULLIF(r.result #> '{replay,cases}','null'::jsonb),"
            " NULLIF(r.result->'cases','null'::jsonb),'[]'::jsonb)) AS pair"
            " WHERE pair #>> '{candidate,status}' IN "
            " ('external_blocked','failed','cancelled','assessment_pending','timeout','timed_out')"
            " OR NULLIF(pair #>> '{candidate,error}','') IS NOT NULL) AS blocked "
            f"FROM {self.table('skill')} r LEFT JOIN {self.schema}.worker_tasks w "
            " ON w.tenant_id=r.tenant_id AND w.task_id=r.run_id "
            "WHERE r.created_at <= $5 AND ("
            " (r.input #>> '{job,job_id}'=$2 AND r.input #>> '{job,candidate_revision}'=$3"
            " AND COALESCE(r.input->>'candidate_hash',r.input #>> '{job,candidate_tree_sha256}',$4)=$4)"
            " OR r.input #>> ARRAY['spec','metadata','candidate_revisions',$1,'tree']=$4"
            " OR (r.subject_id=$1 AND r.input #>> '{spec,branches,candidate,content_hash}'=$4)) "
            "ORDER BY r.created_at,r.run_id",
            name, candidate_id, str(revision), tree, cutoff,
        )
        return [{**dict(row), "checklist": unpack(row["checklist"]) or {}} for row in rows]
