import json

import pytest

from team_skills.evolution.experience.distillation import distill_selected


@pytest.mark.asyncio
async def test_selected_experience_uses_tool_receipts_and_grounds_notes_in_archived_turns():
    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            turns = payload["turns"]
            assert [turn["turn"] for turn in turns] == [1, 3, 4]
            assert turns[0]["assistant"] == "I rendered a preview and compared key frames."
            assert turns[0]["tool_errors"] == ["render: time limit reached"]
            assert turns[1]["tool_receipts"] == [{"tool": "inspect", "result": "preview has 120 frames"}]
            assert "abcdefghijklmnop" not in messages[1]["content"]
            assert "archive-selected-42" not in messages[1]["content"]
            row = {"title": "Inspect the preview", "when": "When iterating on motion",
                   "procedure": "Compare key frames on a short preview", "check": "Check the expected frame count"}
            return json.dumps({"notes": [
                {**row, "signal_ids": ["invented"]},
                {**row, "signal_ids": [turns[0]["id"], turns[1]["id"]]},
            ]})

    notes = await distill_selected(Model(), name="video", published={"SKILL.md": b"# Current manual"}, sessions=[{
        "session_id": "archive-selected-42",
        "turns": [
            {"prompt_text": "Can we check a preview?",
             "response_text": "I rendered a preview and compared key frames.",
             "tool_errors": [{"tool_name": "render", "content": "time limit reached"}]},
            {},
            {"prompt_text": "access_token=abcdefghijklmnop", "tool_results": [
                {"tool_name": "inspect", "content": "preview has 120 frames"},
            ]},
            {"prompt_text": "这版做得很好"},
        ],
    }])
    assert len(notes) == 1
    assert notes[0]["sources"] == [
        {"session_id": "archive-selected-42", "turn": 1}, {"session_id": "archive-selected-42", "turn": 3},
    ]


@pytest.mark.asyncio
async def test_timeout_splits_evidence_and_reuses_completed_windows_on_retry():
    saved, requested = {}, []
    last_turn_ready = False

    async def checkpoint(key, call):
        if key not in saved:
            saved[key] = await call()
        return saved[key]

    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            turns = payload["turns"]
            ids = tuple(t["turn"] for t in turns)
            requested.append(ids)
            if len(ids) > 2 or (ids[-1] == 4 and not last_turn_ready):
                raise TimeoutError
            return json.dumps({"notes": [
                {"title": f"Check {t['turn']}", "when": "When revising visuals",
                 "procedure": "Make a short preview", "check": "Review timing", "signal_ids": [t["id"]]}
                for t in turns
            ]})

    inputs = {"name": "video", "published": {"SKILL.md": b"# Current manual"},
              "sessions": [{"session_id": "retained-session", "turns": [
                  *({"prompt_text": f"Request {i}"} for i in range(3)),
                  {"prompt_text": "这版做得很好"},
              ]}], "checkpoint": checkpoint}
    with pytest.raises(TimeoutError):
        await distill_selected(Model(), **inputs)
    assert (1, 2) in requested and (3,) in requested and (4,) in requested
    requested.clear()
    last_turn_ready = True
    notes = await distill_selected(Model(), **inputs)
    assert (1, 2) not in requested
    assert [n["sources"][0]["turn"] for n in notes] == [1, 2, 3, 4]


@pytest.mark.asyncio
async def test_selected_session_supplies_skill_duties_and_handoff_evidence_in_one_call():
    duty = "Generate 3D assets and verify that the exported GLB opens."

    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            assert payload["skill_md"] == duty
            first = payload["turns"][0]
            assert "reopen" in first["user"]
            return json.dumps({"notes": [{
                "title": "Reusable asset", "when": "For a product model",
                "procedure": "Export the GLB for the composer", "check": "Reopen the exported asset",
                "signal_ids": [first["id"]],
            }]})

    [note] = await distill_selected(Model(), name="seed3d", published={"SKILL.md": duty.encode()}, sessions=[{
        "session_id": "asset-case-a", "turns": [
            {"prompt_text": "Please export a GLB for assembly and reopen it first."},
            {"prompt_text": "Let me see the export preview."},
            {"prompt_text": "这版做得很好"},
        ],
    }])
    assert note["path"] == "references/experience/Reusable asset.md"
    assert note["sources"] == [{"session_id": "asset-case-a", "turn": 1}]
