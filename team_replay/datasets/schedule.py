"""Dispatch independent historical Dataset synthesis from archived Sessions."""
import logging
from datetime import timedelta

from session_ingestion.queries import SessionQueries

from .._util import stable_hash
from ..commands import enqueue
from ..config import load_replay_config
from .delivery_admission import MIN_DELIVERY_ROUNDS, delivery_turns
from .repository import DatasetRepository, lock
from .selection import select_cases

PREFIX = "dataset-auto-"
ACTIVE = ("queued", "running", "retry_wait", "waiting_external", "reconciling")
LOGGER = logging.getLogger(__name__)


def automatic_run_id(source):
    return PREFIX + stable_hash([source["native_id"], source["content_hash"]])[:32]


async def dataset_synthesis_tick(services, *, tenant_id):
    async with services.tx.tenant_tx(tenant_id) as conn:
        config = await load_replay_config(services.extras["config_repo"], conn)
        skill_id = config.config.get("dataset_synthesis_skill")
        if config.config.get("dataset_synthesis_automatic") is not True or not skill_id:
            return {"state": "disabled"}
        await lock(conn, tenant_id, "dataset-synthesis-schedule")
        schema = services.tx.pool.schema
        # Use the task ledger rather than host memory for cross-replica dispatch.
        ledger = await conn.fetch(
            f"SELECT task_id,status,created_at FROM {schema}.worker_tasks WHERE task_id LIKE $1",
            PREFIX + "%",
        )
        if any(row["status"] in ACTIVE for row in ledger):
            return {"state": "active"}
        now = await conn.fetchval("SELECT now()")
        if ledger and now - max(row["created_at"] for row in ledger) < timedelta(minutes=5):
            return {"state": "waiting"}
        tried = {row["task_id"] for row in ledger}
        covered = await DatasetRepository(services.tx).recorded_dataset_sources(conn)
        sources = await SessionQueries(services.tx).dataset_synthesis_sources(
            conn, skill_id=skill_id, since=now - timedelta(days=14),
        )
        for source in sources:
            run_id = automatic_run_id(source)
            if run_id in tried or {source["native_id"], source["session_id"]} & covered:
                continue
            try:
                cases = await select_cases(conn, services, {"session_ids": [source["session_id"]]})
            except (ValueError, OSError) as exc:
                LOGGER.warning("dataset.synthesis_source_unavailable", extra={
                    "session_id": source["session_id"], "error_type": type(exc).__name__,
                })
                continue
            session = cases[0]["provenance"]["session_snapshot"]
            if sum(bool(turn["user"].strip()) for turn in delivery_turns(session)) < MIN_DELIVERY_ROUNDS:
                continue
            await enqueue(
                conn, services, tenant_id=tenant_id, domain="dataset", run_id=run_id, subject_id=skill_id,
                request={"trigger": "automatic", "session_ids": [source["session_id"]]},
                dataset={"document": {"dataset_id": "", "cases": cases}, "document_hash": "",
                         "skill_id": skill_id, "skill_revision": None, "trigger": "automatic"},
                operation="synthesis",
            )
            return {"state": "enqueued", "job_id": run_id}
        return {"state": "no_new_sources"}
