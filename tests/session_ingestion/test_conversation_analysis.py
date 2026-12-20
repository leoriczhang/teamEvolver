import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from session_ingestion.commands import accept
from session_ingestion.conversation import identity
from session_ingestion.handlers import SessionIngestionDeps, register_handlers
from session_ingestion.payloads import SessionPayloads
from session_ingestion.queries import SessionQueries
from session_ingestion.stages import SessionStages
from team_skills.evolution.repository import EvolutionRepository
from teamEvolver.config_runtime import ConfigRepository
from teamEvolver.runtime.services import build_services
from teamEvolver.runtime.worker import process_once
from teamEvolver.tenants.registry import TenantContext, reset_current_tenant, set_current_tenant


@pytest.mark.postgres
def test_whole_conversation_is_the_model_and_skill_input_including_late_turns(pg_env):
    tx, tenant, source = pg_env.tx, "alpha", "b" * 64
    calls = []
    store = SessionPayloads(tx)

    async def judge(doc):
        calls.append([t["prompt_text"] for t in doc["turns"]])
        doc.update(value_judge={"decision": "valuable", "mode": "merged"}, _summary="one workflow",
                   _judge_scores={"source": "llm", "overall_score": 9})
        return doc["value_judge"]

    async def trace(doc):
        return []

    async def no_split(*args):
        pytest.fail("native conversation should not split at upload or topic boundaries")

    runner = SessionStages(store, no_split, judge, trace)
    services = build_services(role="worker", tx=tx, handlers=register_handlers(), extras={
        "config_repo": ConfigRepository(tx), "session_payloads": store,
        "session_ingestion": SessionIngestionDeps(payloads=store, stage_runner=runner)})

    async def run():
        owner = identity("alice", "codex", source)
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)

        async def submit(tag, seq):
            turns = [{"timestamp": (start + timedelta(minutes=i)).isoformat(), "prompt_text": f"requirement {i}",
                      "turn_num": j, "response_text": "observed", "client_turn_id": f"{i:064x}"}
                     for j, i in enumerate(seq, 1)]
            doc = {"session_id": tag, "turns": turns, "runtime": {"type": "codex"},
                   "runtime_context": {"client_source_id": source}, "business_time": turns[0]["timestamp"]}
            return await accept(services, tenant_id=tenant, user_id="alice", account_id="", source="push",
                                external_id=tag, session=doc, dedupe_key=f"push:{tag}")

        async def drain(kind):
            for _ in range(20):
                if await process_once(services, owner_id="test", tenants=(tenant,), kinds=(kind,)) is None:
                    return
            pytest.fail("did not drain")

        first = await submit("first", [2])
        await drain("session.normalize")
        await drain("session.split")
        await drain("session.analyze")
        assert calls == [["requirement 2"]]
        # Arrival before the first archive commits must not make the partial result current.
        await submit("earlier", [1, 2])
        await submit("last", [3])
        await drain("session.normalize")
        await drain("session.archive")
        async with tx.tenant_tx(tenant) as conn:
            assert await SessionQueries(tx).get_session(conn, session_id=owner) is None
        await drain("session.split")
        await drain("session.analyze")
        await drain("session.archive")
        assert calls == [["requirement 2"], ["requirement 1", "requirement 2", "requirement 3"]]
        async with tx.tenant_tx(tenant) as conn:
            batch_id = "session_" + first.ingestion_id
            queries = SessionQueries(tx)
            whole = await queries.get_session(conn, session_id=owner)
            batch = await queries.get_session(conn, session_id=batch_id)
            assert whole["decision"] == "valuable" and batch["decision"] == ""
            assert whole["meta"]["analyzed_batches"] == 3 and whole["meta"]["num_turns"] == 3
            assert [r["session_id"] for r in await queries.evolution_page(conn, session_ids=[batch_id])] == [owner]
            assert [r["session_id"] for r in await EvolutionRepository(tx).pending_experience_sessions(
                conn, limit=10)] == [owner]
        out = await asyncio.to_thread(store.get_session, whole["content_ref"])
        assert out["session_id"] == owner
        assert len(out["turns"][1]["archive_sources"]) == 2
        assert len((await asyncio.to_thread(store.get_session, batch["content_ref"]))["turns"]) == 1
        # A later correction revises the same evidence row; an old in-flight evolution cannot revive it.
        evidence = EvolutionRepository(tx)
        v1 = {"session_id": owner, "content_hash": whole["content_hash"], "_summary": "draft"}
        async with tx.tenant_tx(tenant) as conn:
            await evidence.record_evidence(conn, tenant_id=tenant, name="notes", sessions=[v1])
            assert [r["_summary"] for r in await evidence.evidence(conn, "notes")] == ["draft"]
        await submit("acceptance", [4])
        await drain("session.normalize")
        async with tx.tenant_tx(tenant) as conn:
            assert not await evidence.evidence(conn, "notes")
        for stage in ("split", "analyze", "archive"):
            await drain("session." + stage)
        async with tx.tenant_tx(tenant) as conn:
            fresh = await queries.get_session(conn, session_id=owner)
            assert fresh["content_hash"] != whole["content_hash"]
            v2 = {**v1, "content_hash": fresh["content_hash"], "_summary": "includes final acceptance"}
            for version in [v2, v1]:
                await evidence.record_evidence(conn, tenant_id=tenant, name="notes", sessions=[version])
            assert [r["_summary"] for r in await evidence.evidence(conn, "notes")] == ["includes final acceptance"]

    marker = set_current_tenant(TenantContext(tenant))
    try:
        asyncio.run(run())
    finally:
        reset_current_tenant(marker)
