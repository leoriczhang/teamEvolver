"""User evidence reaches the Worker independently of faults or user attribution."""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from team_skills.evolution.cycle import linked_methodologies
from team_skills.evolution.methodology import TurnSignalCache, _ask, _extract_batch, discover
from team_skills.evolution.session_processing import evidence_user


def session(ident, parent, request, *, user=None):
    return {
        "session_id": ident, "user_alias": user or f"unknown.{ident}",
        "runtime": {"type": "managed-agents", "connection_id": "ma"},
        "runtime_context": {"source_session_id": parent},
        "_summary": "Task succeeded; no tool errors.",
        "turns": [
            {"prompt_text": "Make a game sequence", "response_text": "Draft"},
            {"prompt_text": request, "response_text": "Updated draft"},
        ],
    }


class Model:
    extraction_calls = 0

    async def chat(self, messages, **kwargs):
        data = json.loads(messages[1]["content"])
        if "user_turns" in data:
            self.extraction_calls += 1
            return json.dumps({"signals": [{
                "session_id": r["session_id"], "turn": r["turn"],
                "quote": "fabricated" if r["session_id"] == "bad" else r["text"],
                "kind": "correction", "signal": "Synchronize route with player turn",
            } for r in data["user_turns"] if r["turn"] == 2]})
        ids = [r["signal_id"] for r in data["signals"]]
        return json.dumps({"methods": [{
            "when": "Designing a game route", "procedure": "Update the map on movement and turns",
            "acceptance": "Compare heading at the turn", "signal_ids": ["invented", *ids],
        }]})


@pytest.mark.asyncio
async def test_uses_verifiable_later_turns_from_independent_successful_sessions():
    records = [
        session("city", "native-1", "The minimap should turn with the player."),
        session("ruin", "native-2", "Update the route marker when the character changes direction."),
        session("bad", "native-3", "A task that does not support the claim."),
    ]
    model, cache = Model(), TurnSignalCache()
    methods = await discover(model, name="direction", sessions=records, min_sessions=2, min_users=2,
                             signal_cache=cache)
    assert len(methods) == 1
    assert methods[0]["identity_scope"] == "cross_session_identity_unknown"
    assert [(r["session_id"], r["turn"]) for r in methods[0]["evidence"]] == [("city", 2), ("ruin", 2)]
    await discover(model, name="review", sessions=records[:2], min_sessions=2, min_users=2, signal_cache=cache)
    assert model.extraction_calls == 1
    assert linked_methodologies({"evidence_classification": {"team_skill": [{
        "methodology_id": methods[0]["methodology_id"], "supporting_session_ids": ["city", "ruin"],
    }]}}, methods, records) == methods


@pytest.mark.asyncio
async def test_slow_batch_does_not_block_other_groups_or_discard_their_completed_batch(monkeypatch):
    monkeypatch.setattr("team_skills.evolution.methodology.BATCH_SIZE", 1)
    started, release = asyncio.Event(), asyncio.Event()
    counts = {}

    async def chat(messages, **kwargs):
        [row] = json.loads(messages[1]["content"])["user_turns"]
        sid = row["session_id"]
        counts[sid] = counts.get(sid, 0) + 1
        if sid == "slow" and counts[sid] == 1:
            started.set()
            await release.wait()
            raise TimeoutError("slow batch unavailable")
        return json.dumps({"signals": [{**row, "quote": row["text"], "signal": "request",
                                        "kind": "requirement"}]})

    model = AsyncMock()
    model.chat = chat
    sources = {sid: {"_sop_turns": [{"turn": 1, "text": sid}]} for sid in ("slow", "shared")}
    cache = TurnSignalCache()
    first = asyncio.create_task(cache.get(model, sources))
    try:
        await asyncio.wait_for(started.wait(), 1)
        rows = await asyncio.wait_for(cache.get(model, {"shared": sources["shared"]}), 1)
        assert [row["session_id"] for row in rows] == ["shared"]
        release.set()
        with pytest.raises(TimeoutError):
            await first
        assert len(await cache.get(model, sources)) == 2
        assert counts == {"slow": 2, "shared": 1}
    finally:
        release.set()
        await asyncio.gather(first, return_exceptions=True)
        await cache.close()


@pytest.mark.asyncio
async def test_bad_signal_shape_is_repaired_without_restarting_evolution():
    model = Model()
    valid = [{"session_id": "s", "turn": 2}]
    model.chat = AsyncMock(side_effect=['{"signals": {}}', json.dumps({"signals": valid})])
    payload = {"user_turns": [{"session_id": "s", "turn": 2, "text": "Keep the motion continuous"}]}
    assert await _ask(model, "Extract source signals", payload, "signals") == valid
    first, repair = [call.args[0] for call in model.chat.await_args_list]
    assert repair[:2] == first
    assert json.loads(first[1]["content"]) == payload
    assert "'signals'" in repair[-1]["content"]


@pytest.mark.asyncio
async def test_methodology_does_not_override_the_model_output_budget_with_8k():
    class ConfiguredModel:
        max_tokens = 65_536

        async def chat(self, messages, *, max_tokens, receipt, **kwargs):
            receipt.max_output_tokens = max_tokens
            if max_tokens < self.max_tokens:
                receipt.finish_reason = "length"
                return '{"signals": ['
            return '{"signals": []}'

    assert await _ask(ConfiguredModel(), "Extract source signals", {}, "signals") == []


@pytest.mark.asyncio
async def test_truncated_multi_turn_batch_splits_without_changing_configured_limit():
    sizes = []

    class LimitedModel:
        max_tokens = 8192

        async def chat(self, messages, *, max_tokens, receipt, **kwargs):
            turns = json.loads(messages[1]["content"])["user_turns"]
            assert max_tokens == self.max_tokens
            sizes.append(len(turns))
            if len(turns) > 1:
                receipt.finish_reason = "length"
                return '{"signals": ['
            [turn] = turns
            return json.dumps({"signals": [{**turn, "quote": turn["text"],
                                            "signal": turn["text"], "kind": "requirement"}]})

    batches = await _extract_batch(LimitedModel(), [
        ("session", 1, "Keep text legible", ""), ("session", 2, "Verify final audio", ""),
    ])
    assert sizes == [2, 1, 1]
    assert [item[0]["turn"] for item in batches] == [1, 2]


@pytest.mark.asyncio
async def test_repeated_bad_signal_shape_does_not_masquerade_as_empty_evidence():
    model = Model()
    model.chat = AsyncMock(return_value='{"signals": [null]}')
    with pytest.raises(ValueError, match="valid signals array"):
        await _ask(model, "Extract source signals", {}, "signals")
    assert model.chat.await_count == 2


@pytest.mark.asyncio
async def test_fragments_and_repeated_known_user_do_not_manufacture_independence():
    single_parent = [session("one", "native", "Turn marker"), session("two", "native", "Update map")]
    single_user = [
        session("one", "native-1", "Turn marker", user="user-x"),
        session("two", "native-2", "Update map", user="user-x"),
    ]
    for records in (single_parent, single_user):
        assert await discover(Model(), name="direction", sessions=records, min_sessions=2, min_users=2) == []
    assert not evidence_user("operator", {"meta": {"user_attribution": "connection_default"}})


@pytest.mark.asyncio
async def test_configured_user_minimum_allows_same_user_evidence_without_claiming_cross_user():
    records = [session(str(i), f"native-{i}", "Turn the marker", user="alice") for i in range(3)]
    model = Model()
    model.chat = AsyncMock(wraps=model.chat)
    [method] = await discover(model, name="direction", sessions=records, min_sessions=3, min_users=1)
    assert method["identity_scope"] == "cross_session_single_user"
    prompt = model.chat.await_args.args[0][0]["content"]
    assert "至少 3 个不同实际会话" in prompt and "至少需要 1 位不同用户" in prompt
    assert await discover(model, name="direction", sessions=records, min_sessions=3, min_users=3) == []
    result = {"evidence_classification": {"team_skill": [{
        "methodology_id": method["methodology_id"], "supporting_session_ids": ["0", "1"],
    }]}}
    assert linked_methodologies(result, [method], records) == []
