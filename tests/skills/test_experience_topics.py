import json

import pytest

from team_skills.api.candidates import _materialized_experience
from team_skills.evolution.experience.staging import _indexed_notes
from team_skills.evolution.experience.topics import (
    _planning_inventory,
    _redirect_experience_links,
    _topic_plans,
    merge_experience_topics,
)
from team_skills.evolution.methodology import MethodologyOutputError
from team_skills.evolution.repository import digest


def test_remembered_note_routes_future_evidence_to_the_existing_topic():
    path = "references/experience/节拍.md"
    source = {"session_id": "source-session", "turn": 3}
    note = {"path": "references/experience/强弱拍.md", "markdown": "# 强弱拍\n检查转场。\n", "sources": [source]}
    remembered = {digest(note["markdown"].strip()): path}
    [covered], pending = _indexed_notes([note], {path: b"# Topic"}, remembered)
    assert not pending
    assert (covered["action"], covered["path"], covered["sources"]) == ("covered", path, [source])
    assert _indexed_notes([note], {}, remembered) == ([], [note])


def test_topic_redirect_keeps_chinese_filename_and_escapes_delimiters():
    old = "references/experience/旧经验.md"
    new = "references/experience/三维资产 (核验).md"
    text = "[原文](references/experience/%E6%97%A7%E7%BB%8F%E9%AA%8C.md)"
    assert _redirect_experience_links("SKILL.md", text, {old: new}) == (
        "[原文](references/experience/三维资产%20%28核验%29.md)"
    )


def test_two_established_branches_keep_the_new_shared_title():
    paths = {"a": "close.md", "b": "open.md"}
    proposals = [{"ids": ["a", "b"], "title": "Choose the audio source"}]
    established = {"a": "Disable original audio", "b": "Keep original audio"}
    assert _topic_plans(proposals, paths, established, []) == [("Choose the audio source", ["a", "b"])]


def test_planning_budget_includes_full_text_or_keeps_every_id_with_bounded_prefix():
    payload = {"notes": {"n1": {"title": "配乐"}, "n2": {"title": "字幕"}}, "incoming_ids": ["n2"]}
    originals = {"n1": "中文内容" * 300, "n2": '引号和转义 "\\\n' * 300}
    assert _planning_inventory(payload, originals, 0) == payload
    full = _planning_inventory(payload, originals, 20_000)
    assert {i: note["markdown"] for i, note in full["notes"].items()} == originals
    trimmed = _planning_inventory(payload, originals, 2_000)
    assert len(json.dumps(trimmed, ensure_ascii=False).encode()) <= 2_000
    assert trimmed["incoming_ids"] == ["n2"]
    for ident, note in trimmed["notes"].items():
        assert note["markdown_truncated"] is True
        assert note["markdown"] and originals[ident].startswith(note["markdown"])


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["accepted", "missing_coverage", "separate"])
async def test_topic_composition_requires_coverage_and_respects_independent_review(outcome):
    paths = [f"references/experience/{name}.md" for name in ("audio", "map", "unrelated")]
    bundle = {"SKILL.md": b"# Production", **{p: f"# Article {i}\nFull original {i}".encode()
                                               for i, p in enumerate(paths, 1)}}

    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            if "draft" in payload:
                assert outcome != "missing_coverage"
                assert payload["skill_md"] == "# Production"
                assert set(payload["inputs"]) == {"n1", "n2"}
                return json.dumps({"checks": [{
                    "decision": "reject" if outcome == "separate" else "accept",
                    "reason": "The inputs specify who prepares the evidence and who decides.",
                }]})
            if "notes" in payload:
                assert payload["notes"]["n3"]["title"] == "Article 3"
                assert "markdown" not in payload["notes"]["n3"]
                assert payload["same_title_sets"] == []
                return json.dumps({"topics": [{"ids": ["n1", "n2"], "title": "VR walkthrough"}]})
            assert payload["inputs"] == {
                "n1": "# Article 1\nFull original 1", "n2": "# Article 2\nFull original 2",
            }
            body = ("# VR walkthrough\n\nApplicable scenarios: Indoor video.\n\n"
                    "## Coordinate video and overlays\n\nFollow the route.\n\n## Check map alignment\n\nCompare turns.")
            coverage = [{"id": i, "section": "Coordinate video and overlays", "retained": i}
                        for i in payload["inputs"]]
            coverage.append({"id": "n1", "section": "Check map alignment", "retained": "map turns"})
            return json.dumps({"notes": [{
                "markdown": body, "coverage": coverage[:1] if outcome == "missing_coverage" else coverage,
            }]})

    if outcome == "missing_coverage":
        with pytest.raises(MethodologyOutputError, match="Topic composition did not complete"):
            await merge_experience_topics(Model(), name="production", bundle=bundle)
    elif outcome == "separate":
        assert await merge_experience_topics(Model(), name="production", bundle=bundle) == []
    else:
        [group] = await merge_experience_topics(Model(), name="production", bundle=bundle)
        assert group["paths"] == paths[:2]
        assert group["markdown"].startswith("# VR walkthrough")


@pytest.mark.asyncio
async def test_equal_titles_are_composed_even_when_planner_omits_one_duplicate():
    original = "references/experience/Delivery.md"
    duplicate = "references/experience/Delivery-2.md"
    recovery = "references/experience/Recovery.md"
    bundle = {
        "SKILL.md": b"# Production\n\n## \xe7\xbb\x8f\xe9\xaa\x8c\xe5\xba\x93",
        original: b"# Delivery\n\nApplicable scenarios: Re-delivery.\n\n## Match file identity\n\nCompare the hashes.",
        duplicate: b"# Delivery\n\nApplicable scenarios: Re-delivery.\n\n## Procedure\n\nRecover the old receipt.",
        recovery: b"# Recovery\n\nApplicable scenarios: Byte read fails.\n\n## Procedure\n\nUse the saved receipt.",
    }
    ids = {path: f"n{i}" for i, path in enumerate(sorted((original, duplicate, recovery)), 1)}

    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            if "draft" in payload:
                return json.dumps({"checks": [{"decision": "accept", "reason": "Same delivery task."}]})
            if "notes" in payload:
                assert payload["same_title_sets"] == [[ids[duplicate], ids[original]]]
                assert payload["established_topics"] == {ids[original]: "Delivery"}
                return json.dumps({"topics": [{
                    "title": "Retry delivery", "ids": [ids[duplicate], ids[recovery]],
                }]})
            assert payload["topic"] == "Delivery"
            assert payload["inputs"] == {i: bundle[path].decode() for path, i in ids.items()}
            return json.dumps({"notes": [{
                "markdown": "# Delivery\n\nApplicable scenarios: Re-delivery.\n\n## Match file identity\n\nVerify it.",
                "coverage": [{"id": i, "section": "Match file identity", "retained": "Receipt"}
                             for i in payload["inputs"]],
            }]})

    [group] = await merge_experience_topics(Model(), name="production", bundle=bundle, topic_paths=set(ids))
    assert group["paths"] == sorted(ids)
    assert group["title"] == "Delivery"


@pytest.mark.asyncio
async def test_large_index_matches_distant_notes_and_revises_using_full_evidence():
    def path(i):
        return f"references/experience/Note-{i:02}.md"

    bundle = {
        "SKILL.md": b"# Production",
        **{path(i): (f"# Note {i}\n\nBody {i}\n" + "Detailed evidence. " * 100).encode()
           for i in range(65)},
    }
    old, new = path(0), path(64)
    reviewed = []
    feedback = "Keep the separate client receipt check."

    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            if "rejected_groups" in payload:
                assert len(payload["notes"]) == 63
                assert not {"n1", "n65"} & payload["notes"].keys()
                return json.dumps({"topics": []})
            if "notes" in payload:
                assert len(payload["notes"]) == 65
                assert payload["incoming_ids"] == ["n65"]
                assert "Detailed evidence. " * 100 not in messages[1]["content"]
                return json.dumps({"topics": [{"ids": ["n1", "n65"], "title": "Delivery"}]})
            assert payload["inputs"] == {"n1": bundle[old].decode(), "n65": bundle[new].decode()}
            if "draft" in payload:
                reviewed.append(payload["draft"])
                return json.dumps({"checks": [{
                    "decision": "accept" if feedback in payload["draft"] else "revise", "reason": feedback,
                }]})
            return json.dumps({"notes": [{
                "markdown": "# Delivery\n\nApplicable scenarios: Handoff.\n\n## Check delivery\n\n"
                            + payload.get("review_feedback", "Verify the file."),
                "coverage": [{"id": i, "section": "Check delivery", "retained": "Evidence"}
                             for i in payload["inputs"]],
            }]})

    [group] = await merge_experience_topics(Model(), name="production", bundle=bundle, required_paths={new})
    assert group["paths"] == [old, new]
    assert feedback in group["markdown"] and len(reviewed) == 2


@pytest.mark.asyncio
async def test_topic_rescan_recovers_missed_timeline_and_keeps_independent_check():
    names = ("a-voice-windows", "b-event-anchors", "c-encoded-bytes", "d-scene", "e-labels")
    paths = [f"references/experience/{name}.md" for name in names]
    bundle = {"SKILL.md": b"# Composition",
              **{p: f"# {name}\n\n## Use the evidence\n\nA separate original.".encode()
                 for p, name in zip(paths, names, strict=True)}}
    checked = []

    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            if "rejected_groups" in payload:
                assert set(payload["notes"]) == {"n1", "n2", "n3"}
                assert payload["rejected_groups"] == [{
                    "ids": ["n1", "n3"], "reason": "Time placement and encoded bytes are different checks.",
                }]
                return json.dumps({"topics": [{
                    "ids": ["n1", "n2"], "title": "Align the composition timeline",
                    "rename_reason": "The old title did not cover synchronized picture events.",
                }]})
            if "notes" in payload:
                return json.dumps({"topics": [
                    {"ids": ["n1", "n3"], "title": "Check media"},
                    {"ids": ["n4", "n5"], "title": "Build scenes"},
                ]})
            ids = list(payload["inputs"])
            if "draft" in payload:
                checked.append(tuple(ids))
                return json.dumps({"checks": [{
                    "decision": "reject" if ids == ["n1", "n3"] else "accept",
                    "reason": "Time placement and encoded bytes are different checks.",
                }]})
            body = (f"# {payload['topic']}\n\nApplicable scenarios: Composition.\n\n"
                    "## Align the tracks\n\nVerify the frames.")
            return json.dumps({"notes": [{
                "markdown": body,
                "coverage": [{"id": i, "section": "Align the tracks", "retained": "Separate branch"} for i in ids],
            }]})

    groups = await merge_experience_topics(Model(), name="video-compose", bundle=bundle, topic_paths={paths[0]})
    assert sorted(checked) == [("n1", "n2"), ("n1", "n3"), ("n4", "n5")]
    assert [(g["title"], g["paths"]) for g in groups] == [
        ("Build scenes", paths[3:]), ("Align the composition timeline", paths[:2]),
    ]


def test_candidate_topic_displays_merged_body_once_with_all_source_turns():
    items = {}
    path = "references/experience/walkthrough.md"
    body = "# VR walkthrough\n\n## Align motion\n\nCheck the overlay as the camera moves."
    for turn in (1, 2, 2):
        _materialized_experience(items, {
            "connection_id": "video", "skill_name": "production", "status": "candidate",
            "title": f"Input {turn}", "markdown": f"Raw {turn}", "source_groups": ["case"],
            "sources": [{"session_id": "archive", "turn": turn}],
        }, {path: body.encode()}, path)
    [topic] = items.values()
    assert topic["path"] == path and topic["title"] == "VR walkthrough" and topic["markdown"] == body
    assert [source["turn"] for source in topic["sources"]] == [1, 2]
