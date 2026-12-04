"""User evidence reaches the Worker independently of faults or user attribution."""
import json
from unittest.mock import AsyncMock

import pytest

from team_skills.evolution.cycle import linked_methodologies
from team_skills.evolution.methodology import TurnSignalCache, _ask, discover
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
