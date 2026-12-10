"""Queue a separate Dataset synthesis job for a frozen MA Candidate revision."""
from __future__ import annotations

import json
from collections import defaultdict

from session_ingestion.queries import SessionQueries
from team_replay._util import stable_hash
from team_replay.commands import enqueue
from team_replay.datasets.candidate_selection import freeze_source_evaluation
from team_replay.datasets.repository import DatasetNotFound, lock
from team_skills.candidates.change_evidence import prompt_changes
from team_skills.candidates.repository import CandidateRepository
from team_skills.evolution.repository import EvolutionRepository

PREFIX = "candidate-source-"
ACTIVE = {"queued", "running", "retry_wait", "reconciling", "waiting_external"}


def source_dataset_id(item):
    return PREFIX + stable_hash([item["candidate_id"], item["revision"], item["tree_sha256"]])[:32]


def change_sources(item):
    detail = item["detail"]
    changes = defaultdict(lambda: {"direct": False, "notes": {}})
    for sid in detail.get("session_ids") or []:
        changes[sid]["direct"] = True
    for claim in (detail.get("evidence_classification") or {}).get("team_skill") or []:
        if isinstance(claim, dict):
            for sid in claim.get("supporting_session_ids") or []:
                changes[sid]["direct"] = True
    diff = detail.get("bundle_diff") or {}
    if diff.get("after_tree_sha256") == item["tree_sha256"]:
        paths = {file["path"] for file in diff.get("files") or [] if file.get("status") in {"added", "modified"}}
        for note in (detail.get("experience_batch") or {}).get("sources") or []:
            if note["path"] not in paths:
                continue
            for ref in note["sources"]:
                turns = changes[ref["session_id"]]["notes"].setdefault(note["path"], [])
                if ref["turn"] not in turns:
                    turns.append(ref["turn"])
    return dict(changes)


def source_connection(item):
    detail = item["detail"]
    baseline = detail.get("baseline_identity") or {}
    if baseline.get("backend") == "managed-agents":
        return baseline.get("connection_id", "")
    connections = {row["connection_id"] for row in detail.get("execution_provenance") or []
                   if row.get("connection_id")}
    return next(iter(connections)) if len(connections) == 1 else ""


async def request_source_dataset(conn, services, tenant_id, item):
    connection = source_connection(item)
    changes = change_sources(item) if connection else {}
    if not changes:
        return ""
    run_id = source_dataset_id(item)
    if await services.tasks.get(conn, task_id=run_id):
        return run_id
    refs, missing = [], []
    queries = SessionQueries(services.tx)
    for sid, change in sorted(changes.items()):
        row = await queries.get_session(conn, session_id=sid)
        if not row or not row["content_ref"] or row["meta"].get("ma_connection_id") != connection:
            missing.append({"session_id": sid, "reason": "source_archive_unavailable"})
            continue
        refs.append({"session_id": sid, "content_ref": row["content_ref"], "content_hash": row["content_hash"],
                     "native_session_id": row["meta"].get("ma_parent_session_id") or "", "change": change})
    scope = {key: item[key] for key in ("candidate_id", "revision", "tree_sha256", "skill_name")}
    scope["connection_id"] = connection
    preview = prompt_changes(item["detail"], tree_sha256=item["tree_sha256"]) or {}
    changes = {"rationale": preview.get("rationale"), "files": preview.get("files", [])}
    await enqueue(
        conn, services, tenant_id=tenant_id, domain="dataset", run_id=run_id, subject_id=item["skill_name"],
        request={"candidate": scope},
        dataset={"document": {"dataset_id": ""}, "candidate": {**scope, "changes": changes},
                 "sources": refs, "missing": missing},
        operation="candidate_source",
    )
    return run_id


def validation_connections(item):
    """Match source Dataset precedence, otherwise use the explicit Replay Cases."""
    source = source_connection(item)
    written = item.get("changed_paths") or []
    if isinstance(written, str):
        written = json.loads(written)
    compact_notes = (item.get("diff_tree") and item["diff_tree"] == item.get("tree_sha256") and any(
        note.get("path") in written and note.get("sources")
        for note in (item["detail"].get("experience_batch") or {}).get("sources") or []))
    if source and (change_sources(item) or compact_notes):
        return {source}
    if "case_connection_ids" in item:
        return set(item["case_connection_ids"] or [])
    connections = set()
    for case in item["detail"].get("replay_cases") or []:
        provenance = case.get("provenance") or {}
        runtime = provenance.get("source_runtime") or (provenance.get("session_snapshot") or {}).get("runtime") or {}
        if runtime.get("type") == "managed-agents" and runtime.get("connection_id"):
            connections.add(runtime["connection_id"])
    return connections


async def candidate_source_tick(services, *, tenant_id):
    """Backfill open candidates too, without starting their Replay or publication."""
    async with services.tx.tenant_tx(tenant_id) as conn:
        await lock(conn, tenant_id, "candidate-source-synthesis")
        schema = services.tx.pool.schema
        if await conn.fetchval(
            f"SELECT EXISTS(SELECT 1 FROM {schema}.worker_tasks WHERE task_id LIKE $1 AND "
            "status IN ('queued','running','retry_wait','waiting_external','reconciling'))", PREFIX + "%",
        ):
            return
        repo = CandidateRepository(services.tx)
        for offset in range(0, 200, 25):
            rows = await repo.source_generation_candidates(conn, limit=25, offset=offset)
            for row in rows:
                if not source_connection(row) or await services.tasks.get(conn, task_id=source_dataset_id(row)):
                    continue
                item = await repo.get(conn, row["candidate_id"])
                if item and item["revision"] == row["revision"] and item["status"] in {"open", "validating"}:
                    if await request_source_dataset(conn, services, tenant_id, item):
                        return
            if len(rows) < 25:
                return


async def source_evaluation_inputs(task, services, payload):
    """Freeze the ready source and regression pools once, before the first send."""
    tx, tenant_id = services.tx, task.tenant_id
    history = EvolutionRepository(tx)
    ident = payload["source_dataset_id"]
    async with tx.tenant_tx(tenant_id) as conn:
        cached = await history.branch(conn, task.task_id, "source_dataset")
        if cached is not None:
            return cached
        try:
            inputs = await freeze_source_evaluation(
                conn, tx, dataset_id=ident, candidate=payload, seed=task.task_id,
            )
        except DatasetNotFound:
            upstream = await services.tasks.get(conn, task_id=ident)
            if upstream and upstream["status"] in ACTIVE:
                return None
            inputs = {"replay_cases": [], "replay_sampling": {
                "current_dataset_id": ident, "current_case_count": 0, "historical_selected": 0,
                "source_missing": [{"reason": "candidate_dataset_unavailable"}],
            }}
        await services.tasks.require_current(conn, task)
        await history.save_branch(conn, tenant_id=tenant_id, command_id=task.task_id,
                                  key="source_dataset", session_ids=[], result=inputs)
        return inputs
