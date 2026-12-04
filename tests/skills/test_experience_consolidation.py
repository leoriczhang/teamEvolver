import json

import pytest

from team_skills.evolution.experience_consolidation import consolidate
from team_skills.evolution.experience_staging import _indexed_notes
from team_skills.evolution.methodology import MethodologyOutputError
from team_skills.evolution.repository import digest

PATH = "references/experience/节拍.md"
ORIGINAL = "# 节拍\n\n对照波形，只采信实际听到的节拍。\n"
INCOMING = "# 强弱拍\n\n逐帧检查强拍和弱拍上的转场。\n"
MERGED = "# 节拍\n\n对照波形，逐帧检查实际听到的强拍和弱拍上的转场。\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("issues", [[], ["需要保留波形取证"]])
async def test_update_requires_independent_review_and_keeps_previous_coverage(issues):
    class Model:
        async def chat(self, messages, **kwargs):
            data = json.loads(messages[1]["content"])
            if "existing" in data:
                return json.dumps({"groups": [
                    {"action": "extend", "incoming": ["n1"], "existing": "e1", "markdown": MERGED},
                ]})
            assert data["notes"] == [{"id": "1", "action": "update", "original": ORIGINAL,
                                      "incoming": [INCOMING], "merged": MERGED}]
            return json.dumps({"checks": [{"id": "1", "scope": "owned", "basis": "# Audio cuts", "issues": issues}]})

    source = {"session_id": "source-session", "turn": 3}
    note = {"path": "references/experience/强弱拍.md", "markdown": INCOMING, "sources": [source]}
    task = consolidate(Model(), name="audio", target={"SKILL.md": b"# Audio cuts", PATH: ORIGINAL.encode()},
                       notes=[note])
    if issues:
        with pytest.raises(MethodologyOutputError):
            await task
        return
    [updated] = await task
    assert updated["action"] == "update"
    assert updated["markdown"] == MERGED and updated["path"] == PATH and updated["sources"] == [source]
    assert set(updated["inputs"]) == {digest(INCOMING.strip()), digest(ORIGINAL.strip())}
    remembered = dict.fromkeys(updated["inputs"], PATH)
    target = {PATH: MERGED.encode()}
    [covered], pending = _indexed_notes([note], target, remembered)
    assert not pending and covered["path"] == PATH and covered["action"] == "covered"
    assert _indexed_notes([note], {}, remembered) == ([], [note])


@pytest.mark.asyncio
async def test_similar_title_cannot_hide_missing_steps_in_an_existing_note():
    duty = "按波形和画面核对节拍。"
    choices = []

    class Model:
        async def chat(self, messages, **kwargs):
            data = json.loads(messages[1]["content"])
            if "existing" in data:
                action = "extend" if choices else "covered"
                choices.append(action)
                return json.dumps({"groups": [
                    {"action": action, "incoming": ["n1"], "existing": "e1", "markdown": MERGED},
                ]})
            [note] = data["notes"]
            issues = ["原文没有说明逐帧检查强弱拍上的转场"] if note["action"] == "covered" else []
            assert note["merged"] == (ORIGINAL if issues else MERGED)
            return json.dumps({"checks": [{"id": note["id"], "scope": "owned", "basis": duty, "issues": issues}]})

    [op] = await consolidate(
        Model(), name="audio", target={"SKILL.md": duty.encode(), PATH: ORIGINAL.encode()},
        notes=[{"markdown": INCOMING, "sources": [{"session_id": "sound-source", "turn": 2}]}],
    )
    assert choices == ["covered", "extend"]
    assert op["action"] == "update" and op["path"] == PATH and op["markdown"] == MERGED


@pytest.mark.asyncio
@pytest.mark.parametrize(("scope", "basis", "expected"), [
    ("owned", "Normalize dialogue loudness", "create"),
    ("outside", "", None),
    ("unclear", "", None),
    ("owned", "Make and approve the final edit", None),
])
async def test_first_note_is_checked_against_published_duties(scope, basis, expected):
    class Model:
        async def chat(self, messages, **kwargs):
            data = json.loads(messages[1]["content"])
            assert data["skill_md"] == "Normalize dialogue loudness"
            [row] = data["notes"]
            assert row["action"] == "create" and row["merged"] == markdown
            return json.dumps({"checks": [{"id": row["id"], "scope": scope, "basis": basis, "issues": []}]})

    markdown = "# Dialogue handoff\nDeliver normalized dialogue to the editor.\n"
    if scope == "outside":
        markdown += "Choose the final camera cuts and approve the rendered film.\n"
    task = consolidate(
        Model(), name="dialogue", target={"SKILL.md": b"Make and approve the final edit"},
        published={"SKILL.md": b"Normalize dialogue loudness"},
        notes=[{"markdown": markdown, "sources": [{"session_id": "archive-example", "turn": 1}]}],
    )
    if expected is None:
        assert await task == []
    else:
        [op] = await task
        assert op["action"] == expected and op["markdown"] == markdown


@pytest.mark.asyncio
async def test_scope_drift_introduced_by_merge_rejects_only_the_affected_operation():
    bad_merge = MERGED + "负责决定所有片段的画面构图。\n"
    unrelated = "# 对白\n检查人声清晰度。\n"
    duty = "按波形核对节拍并检查对白清晰度。"

    class Model:
        async def chat(self, messages, **kwargs):
            data = json.loads(messages[1]["content"])
            if "existing" in data:
                return json.dumps({"groups": [
                    {"action": "extend", "incoming": ["n1"], "existing": "e1", "markdown": bad_merge},
                    {"action": "create", "incoming": ["n2"]},
                ]})
            update, create = data["notes"]
            assert update["merged"] == bad_merge
            assert create["merged"] == unrelated
            return json.dumps({"checks": [
                {"id": update["id"], "scope": "outside", "issues": []},
                {"id": create["id"], "scope": "owned", "basis": duty, "issues": []},
            ]})

    [op] = await consolidate(Model(), name="audio", target={"SKILL.md": duty.encode(), PATH: ORIGINAL.encode()},
                             notes=[{"markdown": body, "sources": [{"session_id": sid, "turn": 2}]}
                                    for body, sid in [(INCOMING, "source-one"), (unrelated, "source-two")]])
    assert op["action"] == "create"
    assert op["markdown"] == unrelated
    assert op["sources"] == [{"session_id": "source-two", "turn": 2}]
