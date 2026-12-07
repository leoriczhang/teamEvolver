from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from team_skills.evolution.evidence_range import range_inputs


@pytest.mark.asyncio
@pytest.mark.parametrize("scoped", [True, False])
async def test_preview_counts_past_batch_limit_and_matches_worker_selection(monkeypatch, scoped):
    now = datetime.now(timezone.utc)
    rows = [dict(session_id=f"s{i:03}", content_hash="hash", ingested_at=now, business_time=now, decision="valuable",
                 meta={"used_skills": ["film"], "ma_connection_id": "a", "used_skill_versions": [
                     {"name": "film", "skill_id": "native", "version": 3 if i % 2 else 2}
                 ]}) for i in range(240)]

    async def page(self, conn, *, after, limit, **kwargs):
        return [r for r in rows if not after or r["session_id"] > after[1]][:limit]

    monkeypatch.setattr("session_ingestion.queries.SessionQueries.evolution_page", page)
    tx = SimpleNamespace(pool=SimpleNamespace(schema="fixture"))
    repo = SimpleNamespace(consumed=AsyncMock(return_value={("s001", "hash")}),
                           range_recoverable=AsyncMock(return_value=set()),
                           range_receipts=AsyncMock(return_value=set()))
    rule = dict(skill_id="native", skill_name="film", connection_id="a", min_version=3)
    args = None, repo, tx, {"config": {"evolution_max_sessions": 100, "ma_evidence_ranges": [rule] if scoped else []},
                            "accepted_at": now.isoformat()}
    preview = await range_inputs(*args, preview=True)
    actual = await range_inputs(*args)
    assert preview == {"eligible": 119 if scoped else 239, "batch": len(actual), "limit": 100,
                       "remaining": 19 if scoped else 139, "mode": "manual"}
    assert len(actual) == 100 and actual[0]["session_id"] == ("s003" if scoped else "s000")
