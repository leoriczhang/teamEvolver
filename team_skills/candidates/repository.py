"""Skill candidates repository.

Candidates live in ``skill_candidates`` / ``skill_candidate_files`` /
``skill_candidate_events`` (``003_skills.sql``). Every change is an explicit,
audited transition — never a whole-document overwrite:

- ``status`` follows a closed state machine (:data:`TRANSITIONS`)::

   open ──► validating ──► open    (validation finished, verdict stored)
    │      │
    │      ├──► published    (accepted publish)
    │      └──► rejected
    ├──► published          (force / replay-based publish)
    └──► rejected           (manual reject)

 ``published`` and ``rejected`` are terminal.
- ``verdict`` is the single central validation result: ``accept`` / ``reject``
 / ``inconclusive`` (no quorum, no vote aggregation).
- Human marks: ``reviewed`` is manual; publish auto-sets ``adopted``; reject
 auto-sets ``rejected``.
- Editing content bumps ``revision`` and clears the stale verdict/evaluation;
 a transition guarded by ``expected_revision`` refuses to act on a revision the
 caller did not see.

Each transition takes the candidate row lock, writes the new state and appends
one ``skill_candidate_events`` row in the caller's transaction. Only this
domain's tables are touched.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Mapping

from team_skills.candidates.change_evidence import prompt_changes, revision_evidence
from team_skills.config import BundleLimits
from team_skills.evolution.repository import lock_key
from team_skills.library.bundle import bundle_tree_sha256, diff_skill_bundles
from team_skills.library.repository import (
    SkillLibraryError,
    SkillNotFound,
    assemble_bundle,
    bundle_metadata,
    put_blobs,
    validate_bundle,
    validate_skill_name,
)
from teamEvolver.database.transaction import TransactionManager

STATUSES = ("open", "validating", "published", "rejected", "archived")
TERMINAL = frozenset({"published", "rejected", "archived"})
VERDICTS = ("accept", "reject", "inconclusive")
MARKS = ("reviewed", "adopted", "rejected")
BASELINE_FUSION_ACTOR = "system:baseline-fusion"

TRANSITIONS: dict[str, frozenset[str]] = {
    "open": frozenset({"validating", "published", "rejected", "archived"}),
    "validating": frozenset({"open", "published", "rejected", "archived"}),
    "published": frozenset(),
    "rejected": frozenset(),
    "archived": frozenset(),
}


class CandidateStateError(SkillLibraryError):
    """An illegal transition or a stale revision (maps to HTTP 409)."""

    status_code = 409


def new_candidate_id(skill_name: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"{stamp}-{skill_name.lower()}-{uuid.uuid4().hex[:8]}"


def _loads(value: Any) -> Any:
    if value is None:
        return {}
    if isinstance(value, (dict, list)):
        return value
    return json.loads(value)


class CandidateRepository:
    """Persistence for candidates and their audited state transitions."""

    def __init__(self, tx: TransactionManager) -> None:
        self._tx = tx

    @property
    def _schema(self) -> str:
        return self._tx.pool.schema

    async def record_topic_changes(self, conn, *, candidate, paths, tenant_id):
        """Append the actual body changes made to this Candidate revision."""
        if paths:
            await conn.executemany(
                f"INSERT INTO {self._schema}.skill_experience_topic_changes "
                "(tenant_id,candidate_id,candidate_revision,path,source_session_ids) VALUES ($1,$2,$3,$4,$5) "
                "ON CONFLICT DO NOTHING",
                [(tenant_id, candidate["candidate_id"], candidate["revision"], path, sources)
                 for path, sources in paths.items()],
            )

    _COLUMNS = (
        "candidate_id, skill_name, proposed_action, status, verdict, revision, base_version, "
        "tree_sha256, reviewed, adopted, rejected, published_version, mutation_id, "
        "validate_task_id, detail, evaluation, decision, created_at, updated_at, decided_at"
    )
    # Exclude evidence and bundles in PostgreSQL, before asyncpg transfers the
    # JSON. Removing them from the HTTP payload alone still loads megabytes per
    # candidate on every queue refresh.
    _COMPACT_COLUMNS = _COLUMNS.replace(
        "detail,",
        "(detail - ARRAY['session_evidence', 'replay_cases', 'evolution_context', "
        "'bundle_diff', 'skill_diff', 'file_changes', 'candidate_skill', 'current_skill', "
        "'candidate_skill_md', 'current_skill_md']::text[]) AS detail, "
        "CASE WHEN jsonb_typeof(detail #> '{bundle_diff,files}') = 'array' "
        "THEN jsonb_path_query_array(detail, '$.bundle_diff.files[*] ? (@.status != \"unchanged\" "
        "&& @.status != \"deleted\").path') "
        "ELSE jsonb_path_query_array(detail, '$.file_changes[*].path') END "
        "AS changed_paths, "
        "detail#>>'{bundle_diff,after_tree_sha256}' AS diff_tree, "
        "ARRAY(SELECT f->>'path' FROM jsonb_array_elements(nullif(detail#>'{bundle_diff,files}','null')) f "
        "WHERE f->>'status' <> 'unchanged') AS validation_paths, "
        "ARRAY(SELECT DISTINCT runtime->>'connection_id' "
        "FROM jsonb_array_elements(nullif(detail->'replay_cases','null')) rc "
        "CROSS JOIN LATERAL (SELECT coalesce(nullif(nullif(rc#>'{provenance,source_runtime}','null'),'{}'), "
        "rc#>'{provenance,session_snapshot,runtime}') AS runtime) rt "
        "WHERE runtime->>'type'='managed-agents' AND runtime->>'connection_id' IS NOT NULL) AS case_connection_ids,",
    )

    @staticmethod
    def _row(row: Any) -> dict[str, Any]:
        item = dict(row)
        for key in ("detail", "evaluation", "decision"):
            item[key] = _loads(item.get(key))
        return item

    # -- reads ------------------------------------------------------------ #

    async def get(self, conn: Any, candidate_id: str, *, for_update: bool = False) -> dict[str, Any] | None:
        lock = " FOR UPDATE" if for_update else ""
        row = await conn.fetchrow(
            f"SELECT {self._COLUMNS} FROM {self._schema}.skill_candidates WHERE candidate_id = $1{lock}",
            candidate_id,
        )
        return self._row(row) if row is not None else None

    async def require(self, conn: Any, candidate_id: str, *, for_update: bool = False) -> dict[str, Any]:
        item = await self.get(conn, candidate_id, for_update=for_update)
        if item is None:
            raise SkillNotFound(f"candidate not found: {candidate_id}")
        return item

    async def list(
        self, conn: Any, *, scope: str = "open", limit: int = 20, offset: int = 0, compact: bool = False
    ) -> tuple[list[dict[str, Any]], int]:
        """Bounded page of candidates. Published candidates are ordered by publication time."""
        statuses = {
            "open": ["open", "validating"],
            "processed": ["published", "rejected", "archived"],
            "published": ["published"],
            "all": list(STATUSES),
        }.get(scope)
        if statuses is None:
            raise SkillLibraryError(f"invalid candidate scope: {scope!r}")
        limit = max(1, min(200, int(limit)))
        offset = max(0, int(offset))
        total = await conn.fetchval(
            f"SELECT count(*) FROM {self._schema}.skill_candidates WHERE status = ANY($1::text[])",
            statuses,
        )
        columns = self._COMPACT_COLUMNS if compact else self._COLUMNS
        order = "decided_at DESC NULLS LAST" if scope == "published" else "updated_at DESC"
        rows = await conn.fetch(
            f"SELECT {columns} FROM {self._schema}.skill_candidates "
            f"WHERE status = ANY($1::text[]) ORDER BY {order}, candidate_id "
            "LIMIT $2 OFFSET $3",
            statuses,
            limit,
            offset,
        )
        return [self._row(row) for row in rows], int(total or 0)

    async def live_for_skill(self, conn: Any, skill_name: str, *, for_update: bool = True) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            f"SELECT {self._COLUMNS} FROM {self._schema}.skill_candidates "
            "WHERE skill_name = $1 AND status IN ('open', 'validating')" + (" FOR UPDATE" if for_update else ""),
            skill_name,
        )
        return self._row(row) if row is not None else None

    async def _guard_routing_source(self, conn, skill_name, *, owner=""):
        reserved = await conn.fetchval(
            f"SELECT candidate_id FROM {self._schema}.skill_candidates "
            "WHERE status='validating' AND candidate_id<>$2 "
            "AND detail#>>'{routing_merge,connection_id}' <> '' "
            "AND detail#>'{routing_merge,sources}' @> jsonb_build_array(jsonb_build_object('name',$1::text)) "
            "LIMIT 1", skill_name, owner,
        )
        if reserved:
            raise CandidateStateError("该 Skill 的候选正在参与方舟归并验证或发布")

    async def source_generation_candidates(self, conn, *, limit, offset):
        rows = await conn.fetch(
            "SELECT candidate_id,revision,tree_sha256,"
            "jsonb_build_object('baseline_identity',detail->'baseline_identity',"
            "'execution_provenance',detail->'execution_provenance') AS detail "
            f"FROM {self._schema}.skill_candidates WHERE status IN ('open','validating') "
            "AND (detail#>>'{baseline_identity,backend}'='managed-agents' OR detail ? 'execution_provenance') "
            "ORDER BY updated_at DESC,candidate_id LIMIT $1 OFFSET $2",
            limit, offset,
        )
        return [self._row(row) for row in rows]

    async def experience_cleanup_cutoffs(self, conn):
        """Only explicit Candidate maintenance retires a prior experience queue."""
        rows = await conn.fetch(
            "SELECT coalesce(detail #>> '{baseline_identity,connection_id}','') AS connection_id, "
            "skill_name, max((decision->>'experience_draft_cutoff')::timestamptz) AS cutoff "
            f"FROM {self._schema}.skill_candidates WHERE status='archived' "
            "AND decision ? 'experience_draft_cutoff' GROUP BY 1,2"
        )
        return {(r["connection_id"], r["skill_name"]): r["cutoff"] for r in rows}

    async def live_experience_topics(self, conn, *, limit):
        rows = await conn.fetch(
            f"SELECT {self._COLUMNS} FROM {self._schema}.skill_candidates "
            "WHERE status IN ('open', 'validating') AND detail->'experience_batch'->'topic_paths' <> '[]'::jsonb "
            "ORDER BY updated_at DESC, candidate_id LIMIT $1",
            limit,
        )
        return [self._row(row) for row in rows]

    async def published_for_head(self, conn: Any, head: dict[str, Any]) -> dict[str, Any] | None:
        """Resolve publication evidence for the exact backend, resource and version."""
        native = head.get("backend") == "managed-agents"
        row = await conn.fetchrow(
            f"SELECT {self._COLUMNS} FROM {self._schema}.skill_candidates "
            "WHERE skill_name=$1 AND published_version=$2 AND status='published' AND ("
            "($3 AND detail->'baseline_identity'->>'connection_id'=$4 "
            "AND detail->'baseline_identity'->>'skill_id'=$5) "
            "OR (NOT $3 AND NOT (detail ? 'baseline_identity'))) "
            "ORDER BY updated_at DESC LIMIT 1",
            head["name"], head["version"], native, head.get("connection_id") or "", head.get("skill_id") or "",
        )
        return self._row(row) if row is not None else None

    async def record_experience_batch(self, conn, item, batch):
        """Record additional sources without changing bundle revision or Replay verdict."""
        await conn.execute(
            f"UPDATE {self._schema}.skill_candidates SET detail = detail || $2::jsonb WHERE candidate_id=$1",
            item["candidate_id"],
            json.dumps({"experience_batch": batch, "experience": {"sources": batch["sources"]}}),
        )

    async def read_bundle(self, conn: Any, candidate_id: str) -> dict[str, bytes]:
        rows = await conn.fetch(
            f"SELECT f.path, f.sha256, b.content FROM {self._schema}.skill_candidate_files f "
            f"JOIN {self._schema}.skill_blobs b ON b.tenant_id = f.tenant_id AND b.sha256 = f.sha256 "
            "WHERE f.candidate_id = $1 ORDER BY f.path",
            candidate_id,
        )
        bundle = assemble_bundle(rows)
        item = await self.require(conn, candidate_id)
        if bundle_tree_sha256(bundle) != item["tree_sha256"]:
            raise RuntimeError("candidate bundle tree hash mismatch")
        return bundle

    async def events(self, conn: Any, candidate_id: str) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            "SELECT seq, kind, from_status, to_status, revision, actor, detail, created_at "
            f"FROM {self._schema}.skill_candidate_events WHERE candidate_id = $1 ORDER BY seq",
            candidate_id,
        )
        out = []
        for row in rows:
            item = dict(row)
            item["detail"] = _loads(item.get("detail"))
            out.append(item)
        return out

    async def rejection_sources(self, conn: Any, tenant_id: str) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            f"SELECT e.candidate_id, e.revision AS candidate_revision, c.skill_name, e.detail->'rejection' AS feedback "
            f"FROM {self._schema}.skill_candidate_events e "
            f"JOIN {self._schema}.skill_candidates c USING (tenant_id, candidate_id) "
            "WHERE e.tenant_id=$1 AND e.kind='transition' AND e.to_status='rejected' "
            "AND e.detail ? 'rejection' AND e.detail #>> '{rejection,category}' IS DISTINCT FROM 'deferred' "
            "ORDER BY e.created_at DESC, e.candidate_id, e.seq DESC LIMIT 50",
            tenant_id,
        )
        return [{**dict(row), "feedback": _loads(row["feedback"])} for row in rows]

    async def rejected_routing_directions(self, conn: Any, limit: int = 30) -> list[dict[str, Any]]:
        """Team-rejected consolidation directions, newest first, for routing review."""
        rows = await conn.fetch(
            f"SELECT candidate_id, skill_name, proposed_action, decided_at, "
            f"decision->'rejection' AS rejection, "
            f"coalesce(detail #>> '{{routing_merge,target}}', skill_name) AS target, "
            f"detail #> '{{routing_merge,sources}}' AS sources "
            f"FROM {self._schema}.skill_candidates "
            "WHERE status='rejected' AND detail ? 'routing_merge' "
            "ORDER BY decided_at DESC NULLS LAST, candidate_id DESC LIMIT $1",
            limit,
        )
        out = []
        for row in rows:
            item = dict(row)
            sources = [
                str(source["name"]) for source in _loads(item.get("sources"))
                if isinstance(source, dict) and source.get("name")
            ]
            if not item.get("target") or not sources:
                continue
            out.append({
                "candidate_id": item["candidate_id"],
                "target": str(item["target"]),
                "sources": sources,
                "proposed_action": str(item.get("proposed_action") or ""),
                "rejection": _loads(item.get("rejection")),
                "decided_at": item["decided_at"].isoformat() if item.get("decided_at") else "",
            })
        return out

    # -- write helpers ----------------------------------------------------- #

    async def _event(
        self,
        conn: Any,
        *,
        tenant_id: str,
        candidate_id: str,
        kind: str,
        from_status: str = "",
        to_status: str = "",
        revision: int,
        actor: str = "",
        detail: dict[str, Any] | None = None,
    ) -> None:
        await conn.execute(
            f"INSERT INTO {self._schema}.skill_candidate_events "
            "(tenant_id, candidate_id, seq, kind, from_status, to_status, revision, actor, detail) "
            "SELECT $1, $2, COALESCE(MAX(seq), 0) + 1, $3, $4, $5, $6, $7, $8::jsonb "
            f"FROM {self._schema}.skill_candidate_events WHERE candidate_id = $2",
            tenant_id,
            candidate_id,
            kind,
            from_status,
            to_status,
            int(revision),
            actor,
            json.dumps(detail or {}),
        )

    async def _write_files(
        self, conn: Any, *, tenant_id: str, candidate_id: str, bundle: Mapping[str, bytes]
    ) -> None:
        records = await put_blobs(conn, self._schema, tenant_id, bundle)
        await conn.execute(
            f"DELETE FROM {self._schema}.skill_candidate_files WHERE candidate_id = $1", candidate_id
        )
        await conn.executemany(
            f"INSERT INTO {self._schema}.skill_candidate_files "
            "(tenant_id, candidate_id, path, sha256, size) VALUES ($1, $2, $3, $4, $5)",
            [(tenant_id, candidate_id, r["path"], r["sha256"], int(r["size"])) for r in records],
        )

    @staticmethod
    def _check_revision(item: dict[str, Any], expected_revision: int | None) -> None:
        if expected_revision is not None and int(expected_revision) != int(item["revision"]):
            raise CandidateStateError("candidate revision changed; reload before acting")

    # -- mutations --------------------------------------------------------- #

    async def lock_merge_inputs(self, conn, *, tenant_id, inputs):
        """Lock and compare every frozen input before writing anything in the caller's transaction."""
        if not inputs or len({item["candidate_id"] for item in inputs}) != len(inputs):
            raise CandidateStateError("merge inputs must be distinct")
        for name in sorted({item["skill_name"] for item in inputs}):
            await lock_key(conn, tenant_id, f"candidate-skill:{name}")
        for expected in sorted(inputs, key=lambda item: item["candidate_id"]):
            actual = await self.require(conn, expected["candidate_id"], for_update=True)
            if actual["status"] != "open" or any(
                actual[key] != expected[key] for key in ("skill_name", "revision", "base_version", "tree_sha256")
            ):
                raise CandidateStateError("merge input changed while planning; reload Candidates")

    async def finish_merge(self, conn, *, tenant_id, target, inputs):
        """Retain source Bundles and evaluations; archive only after target revision succeeds."""
        if target["candidate_id"] != inputs[0]["candidate_id"] or target["revision"] != inputs[0]["revision"] + 1:
            raise CandidateStateError("merge target revision does not match frozen input")
        for source in inputs[1:]:
            await self.transition(
                conn, tenant_id=tenant_id, candidate_id=source["candidate_id"], to_status="archived",
                actor="evolution", expected_revision=source["revision"],
                reason=f"Merged into {target['candidate_id']} r{target['revision']}",
                decision={"status": "merged", "merged_into": target["candidate_id"],
                          "target_revision": target["revision"], "source": source},
            )
        await self._event(
            conn, tenant_id=tenant_id, candidate_id=target["candidate_id"],
            kind="feedback", from_status="open", to_status="open", revision=target["revision"],
            actor="evolution", detail={"consolidation": {"inputs": inputs}},
        )

    async def archive_for_skill(self, conn, *, tenant_id, skill_name, actor, reason, cloud_identity=None):
        """Retire the live package; retain files, evaluations and event history."""
        await lock_key(conn, tenant_id, f"candidate-skill:{skill_name}")
        live = await self.live_for_skill(conn, skill_name)
        if live is None:
            return []
        if cloud_identity is not None:
            origin = live["detail"].get("baseline_identity") or {}
            if any(origin.get(key) != value for key, value in cloud_identity.items()):
                return []
        await self.transition(
            conn, tenant_id=tenant_id, candidate_id=live["candidate_id"],
            to_status="archived", actor=actor, reason=reason,
            decision={"status": "archived", "reason": reason},
        )
        return [live["candidate_id"]]

    async def create(
        self,
        conn: Any,
        *,
        tenant_id: str,
        skill_name: str,
        bundle: Mapping[str, bytes | bytearray | str],
        limits: BundleLimits,
        proposed_action: str = "update",
        base_version: int = 0,
        detail: dict[str, Any] | None = None,
        candidate_id: str = "",
        actor: str = "evolution",
    ) -> dict[str, Any]:
        """Insert a new ``open`` candidate, or revise the live one for the skill.

        At most one live candidate per skill exists (partial unique index); a
        later evolution cycle revises it in place, bumping ``revision`` and
        clearing the stale verdict.
        """
        skill_name = validate_skill_name(skill_name)
        if proposed_action not in {"create", "update"}:
            raise SkillLibraryError(f"invalid proposed_action: {proposed_action!r}")
        clean = validate_bundle(skill_name, bundle, limits)
        tree = bundle_metadata(skill_name, clean)["tree_sha256"]
        await lock_key(conn, tenant_id, f"candidate-skill:{skill_name}")
        await self._guard_routing_source(conn, skill_name)
        live = await self.live_for_skill(conn, skill_name)
        if live is not None:
            return await self._revise(
                conn, tenant_id=tenant_id, item=live, bundle=clean, tree=tree,
                detail=detail, base_version=base_version, actor=actor,
            )
        candidate_id = candidate_id or new_candidate_id(skill_name)
        await conn.execute(
            f"INSERT INTO {self._schema}.skill_candidates "
            "(tenant_id, candidate_id, skill_name, proposed_action, base_version, tree_sha256, detail) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)",
            tenant_id,
            candidate_id,
            skill_name,
            proposed_action,
            int(base_version),
            tree,
            json.dumps(detail or {}),
        )
        await self._write_files(conn, tenant_id=tenant_id, candidate_id=candidate_id, bundle=clean)
        await self._event(
            conn, tenant_id=tenant_id, candidate_id=candidate_id, kind="created",
            to_status="open", revision=1, actor=actor,
            detail={
                "tree_sha256": tree, **revision_evidence(detail, base_version=base_version, tree_sha256=tree),
                **({"experience_batch": detail["experience_batch"]} if detail and detail.get("experience_batch")
                   else {}),
            },
        )
        return await self.require(conn, candidate_id)

    async def _revise(
        self,
        conn: Any,
        *,
        tenant_id: str,
        item: dict[str, Any],
        bundle: dict[str, bytes],
        tree: str,
        detail: dict[str, Any] | None,
        base_version: int,
        actor: str,
    ) -> dict[str, Any]:
        candidate_id = item["candidate_id"]
        await self._guard_routing_source(conn, item["skill_name"])
        rebuild = ((detail or {}).get("routing_merge") or {}).get("rebuilt_from")
        same_merge = (rebuild == {"candidate_id": candidate_id, "revision": item["revision"],
                                  "tree_sha256": item["tree_sha256"]} and item["status"] == "open" and
                      (detail or {}).get("routing_merge", {}).get("sources") ==
                      (item["detail"].get("routing_merge") or {}).get("sources"))
        if not same_merge and item["detail"].get("routing_merge") and actor in {
            "evolution", "experience-distillation", BASELINE_FUSION_ACTOR,
        }:
            raise CandidateStateError("已有待审归并；请先发布或驳回，避免覆盖归并范围")
        if actor == "evolution" and int(item["base_version"]) != int(base_version):
            raise CandidateStateError("candidate baseline changed; archive the old package before evolving")
        if item["status"] == "validating" and actor == "evolution":
            raise CandidateStateError("candidate is validating; wait for Replay to finish before revising")
        revision = int(item["revision"]) + 1
        merged = {**item["detail"], **(detail or {})}
        previous = await self.read_bundle(conn, candidate_id)
        previous_changes = prompt_changes(
            {**merged, "bundle_diff": diff_skill_bundles(previous, bundle)}, tree_sha256=tree,
        )
        if actor not in {"evolution", "experience-distillation", BASELINE_FUSION_ACTOR}:
            merged["user_modified"] = True
        await conn.execute(
            f"UPDATE {self._schema}.skill_candidates SET revision = $2, tree_sha256 = $3, "
            "  detail = $4::jsonb, base_version = $5, status = 'open', verdict = '', "
            "  proposed_action = CASE WHEN $5>0 THEN 'update' ELSE 'create' END, "
            "  evaluation = '{}'::jsonb, decision = '{}'::jsonb, validate_task_id = '', updated_at = now() "
            "WHERE candidate_id = $1",
            candidate_id,
            revision,
            tree,
            json.dumps(merged),
            int(base_version),
        )
        await self._write_files(conn, tenant_id=tenant_id, candidate_id=candidate_id, bundle=bundle)
        await self._event(
            conn, tenant_id=tenant_id, candidate_id=candidate_id, kind="revised",
            from_status=item["status"], to_status="open", revision=revision, actor=actor,
            detail={
                "tree_sha256": tree,
                **revision_evidence(merged, base_version=base_version, tree_sha256=tree),
                "previous_revision_changes": previous_changes,
                **({"baseline_fusion": detail["baseline_fusion"]} if detail and detail.get("baseline_fusion") else {}),
                **({"experience_batch": detail["experience_batch"]} if detail and detail.get("experience_batch")
                   else {}),
                **({"change_selection": detail["change_selection"]} if detail and detail.get("change_selection")
                   else {}),
            },
        )
        return await self.require(conn, candidate_id)

    async def rebase(self, conn, *, tenant_id, item, bundle, limits, base_version, detail, actor=BASELINE_FUSION_ACTOR):
        experience_merge = actor != BASELINE_FUSION_ACTOR and bool(detail.get("experience_batch"))
        if (item["status"] != "open" and not (
            experience_merge and item["status"] == "validating"
            and not item["validate_task_id"].startswith("ma-skill:")
            and item["decision"].get("status") != "accepted"
        )):
            raise CandidateStateError("Only an open Candidate may be fused")
        clean = validate_bundle(item["skill_name"], bundle, limits)
        revised = await self._revise(
            conn, tenant_id=tenant_id, item=item, bundle=clean, tree=bundle_tree_sha256(clean),
            detail=detail, base_version=base_version, actor=actor,
        )
        await conn.execute(
            f"UPDATE {self._schema}.skill_candidates SET reviewed=false WHERE candidate_id=$1",
            revised["candidate_id"],
        )
        return {**revised, "reviewed": False}

    async def revise_content(
        self,
        conn: Any,
        *,
        tenant_id: str,
        candidate_id: str,
        bundle: Mapping[str, bytes | bytearray | str],
        limits: BundleLimits,
        actor: str,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        """Human edit of a live candidate before publish (bumps revision)."""
        item = await self.require(conn, candidate_id, for_update=True)
        if item["status"] in TERMINAL:
            raise CandidateStateError("processed candidates are read-only")
        self._check_revision(item, expected_revision)
        clean = validate_bundle(item["skill_name"], bundle, limits)
        tree = bundle_metadata(item["skill_name"], clean)["tree_sha256"]
        if tree == item["tree_sha256"]:
            return item
        return await self._revise(
            conn, tenant_id=tenant_id, item=item, bundle=clean, tree=tree, detail=None,
            base_version=int(item["base_version"]), actor=actor,
        )

    async def select_changes(self, conn, *, tenant_id, item, bundle, actor, detail):
        """Write the already checked selection under the caller's Candidate and head locks."""
        if item["status"] != "open":
            raise CandidateStateError("Only an open Candidate can be changed")
        revised = await self._revise(
            conn, tenant_id=tenant_id, item=item, bundle=bundle,
            tree=bundle_tree_sha256(bundle), detail=detail, base_version=item["base_version"], actor=actor,
        )
        await conn.execute(
            f"UPDATE {self._schema}.skill_candidates SET reviewed=false, adopted=false, rejected=false "
            "WHERE candidate_id=$1", item["candidate_id"],
        )
        return {**revised, "reviewed": False, "adopted": False, "rejected": False}

    async def transition(
        self,
        conn: Any,
        *,
        tenant_id: str,
        candidate_id: str,
        to_status: str,
        actor: str,
        expected_revision: int | None = None,
        verdict: str | None = None,
        evaluation: dict[str, Any] | None = None,
        decision: dict[str, Any] | None = None,
        published_version: int | None = None,
        mutation_id: str | None = None,
        validate_task_id: str | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        """Move a candidate to ``to_status`` along :data:`TRANSITIONS` (audited)."""
        item = await self.require(conn, candidate_id, for_update=True)
        from_status = item["status"]
        await self._guard_routing_source(conn, item["skill_name"], owner=(
            (decision or {}).get("merged_into", "") if to_status == "archived" else ""
        ))
        if to_status not in TRANSITIONS.get(from_status, frozenset()):
            raise CandidateStateError(f"illegal candidate transition {from_status} -> {to_status}")
        self._check_revision(item, expected_revision)
        if verdict is not None and verdict not in VERDICTS:
            raise SkillLibraryError(f"invalid verdict: {verdict!r}")
        sets = ["status = $2", "updated_at = now()"]
        args: list[Any] = [candidate_id, to_status]

        def _set(column: str, value: Any, cast: str = "") -> None:
            args.append(value)
            sets.append(f"{column} = ${len(args)}{cast}")

        if verdict is not None:
            _set("verdict", verdict)
        if evaluation is not None:
            _set("evaluation", json.dumps(evaluation), "::jsonb")
        if decision is not None:
            _set("decision", json.dumps(decision), "::jsonb")
        if published_version is not None:
            _set("published_version", int(published_version))
        if mutation_id is not None:
            _set("mutation_id", mutation_id)
        if validate_task_id is not None:
            _set("validate_task_id", validate_task_id)
        if to_status == "published":
            sets.append("adopted = TRUE")
            sets.append("rejected = FALSE")
        if to_status == "rejected":
            sets.append("rejected = TRUE")
            sets.append("adopted = FALSE")
        if to_status in TERMINAL:
            sets.append("decided_at = now()")
        await conn.execute(
            f"UPDATE {self._schema}.skill_candidates SET {', '.join(sets)} WHERE candidate_id = $1",
            *args,
        )
        await self._event(
            conn, tenant_id=tenant_id, candidate_id=candidate_id, kind="transition",
            from_status=from_status, to_status=to_status, revision=int(item["revision"]),
            actor=actor,
            detail={
                k: v for k, v in {
                    "verdict": verdict, "reason": reason, "published_version": published_version,
                    "mutation_id": mutation_id, "validate_task_id": validate_task_id,
                    "rejection": (decision or {}).get("rejection") if to_status == "rejected" else None,
                }.items() if v not in (None, "")
            },
        )
        return await self.require(conn, candidate_id)

    async def record_validation_blocked(
        self, conn: Any, *, tenant_id: str, candidate_id: str, revision: int, reason: str,
    ) -> None:
        """Audit an acceptance failure without inventing a Replay verdict."""
        item = await self.require(conn, candidate_id, for_update=True)
        self._check_revision(item, revision)
        if item["status"] != "open":
            raise CandidateStateError("blocked validation requires an open candidate")
        evaluation = {
            "status": "blocked", "candidate_revision": revision, "recommended_publish": False,
            "static_validation": item["detail"].get("static_validation") or {},
            "replay": {"status": "blocked", "reason": reason,
                       "runtime_gate": {"status": "inconclusive", "reason": reason}},
        }
        await conn.execute(
            f"UPDATE {self._schema}.skill_candidates SET evaluation=$2::jsonb, updated_at=now() "
            "WHERE candidate_id=$1",
            candidate_id, json.dumps(evaluation),
        )
        await self._event(
            conn, tenant_id=tenant_id, candidate_id=candidate_id, kind="feedback",
            from_status="open", to_status="open", revision=revision, actor="evolution",
            detail={"validation_acceptance": {"status": "blocked", "reason": reason}},
        )

    async def record_verdict(
        self,
        conn: Any,
        *,
        tenant_id: str,
        candidate_id: str,
        revision: int,
        verdict: str,
        evaluation: dict[str, Any],
        actor: str = "validator",
        task_id: str = "",
    ) -> dict[str, Any] | None:
        """Store a central validation verdict for ``revision`` (validating -> open).

        Returns ``None`` (and writes nothing) when the candidate moved on — a
        newer revision or a terminal state — so a late validation result cannot
        overwrite fresher state.
        """
        if verdict not in VERDICTS:
            raise SkillLibraryError(f"invalid verdict: {verdict!r}")
        item = await self.require(conn, candidate_id, for_update=True)
        if int(item["revision"]) != int(revision) or item["status"] in TERMINAL:
            return None
        if task_id and item["validate_task_id"] != task_id:
            return None
        to_status = "open"
        replay = evaluation.get("replay") or {}
        audit = {"verdict": verdict, **{
            key: replay[key] for key in ("validation_method", "ab_verdict") if key in replay
        }}
        from teamEvolver.storage.artifacts import ArtifactStore
        evaluation = await ArtifactStore(self._tx, tenant_id).pack_result(conn, evaluation)
        await conn.execute(
            f"UPDATE {self._schema}.skill_candidates SET status = $2, verdict = $3, "
            "  evaluation = $4::jsonb, updated_at = now() WHERE candidate_id = $1",
            candidate_id,
            to_status,
            verdict,
            json.dumps(evaluation),
        )
        await self._event(
            conn, tenant_id=tenant_id, candidate_id=candidate_id, kind="verdict",
            from_status=item["status"], to_status=to_status, revision=int(revision), actor=actor,
            detail=audit,
        )
        return await self.require(conn, candidate_id)

    async def set_marks(
        self,
        conn: Any,
        *,
        tenant_id: str,
        candidate_id: str,
        changes: dict[str, bool],
        actor: str,
    ) -> dict[str, Any]:
        """Manual human marks. Only ``reviewed`` is user-settable; processed
        candidates are read-only (adopted/rejected follow publish/reject)."""
        if set(changes) != {"reviewed"} or type(changes.get("reviewed")) is not bool:
            raise SkillLibraryError("only reviewed can be marked manually")
        item = await self.require(conn, candidate_id, for_update=True)
        if item["status"] in TERMINAL:
            raise CandidateStateError("processed candidates are read-only")
        if item["reviewed"] == changes["reviewed"]:
            return item
        await conn.execute(
            f"UPDATE {self._schema}.skill_candidates SET reviewed = $2, updated_at = now() "
            "WHERE candidate_id = $1",
            candidate_id,
            changes["reviewed"],
        )
        await self._event(
            conn, tenant_id=tenant_id, candidate_id=candidate_id, kind="feedback",
            from_status=item["status"], to_status=item["status"], revision=int(item["revision"]),
            actor=actor, detail={"reviewed": changes["reviewed"]},
        )
        return await self.require(conn, candidate_id)


__all__ = [
    "STATUSES",
    "TERMINAL",
    "TRANSITIONS",
    "VERDICTS",
    "MARKS",
    "CandidateStateError",
    "CandidateRepository",
    "new_candidate_id",
]
