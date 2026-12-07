import json

import pytest

from team_skills.api.candidates import _materialized_experience
from team_skills.evolution.experience_topics import _redirect_experience_links, merge_experience_topics
from team_skills.evolution.methodology import MethodologyOutputError


def test_topic_redirect_keeps_chinese_filename_and_escapes_delimiters():
    old = "references/experience/旧经验.md"
    new = "references/experience/三维资产 (核验).md"
    text = "[原文](references/experience/%E6%97%A7%E7%BB%8F%E9%AA%8C.md)"
    assert _redirect_experience_links("SKILL.md", text, {old: new}) == (
        "[原文](references/experience/三维资产%20%28核验%29.md)"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_coverage", [False, True])
async def test_topic_composition_reads_full_originals_and_requires_each_source(missing_coverage):
    paths = [f"references/experience/{name}.md" for name in ("audio", "map", "unrelated")]
    bundle = {"SKILL.md": b"# Production", **{p: f"# Article {i}\nFull original {i}".encode()
                                               for i, p in enumerate(paths, 1)}}

    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            if "notes" in payload:
                assert payload["notes"]["n3"]["markdown"] == "# Article 3\nFull original 3"
                return json.dumps({"topics": [{"ids": ["n1", "n2"], "title": "VR walkthrough"}]})
            assert payload["inputs"] == {
                "n1": "# Article 1\nFull original 1", "n2": "# Article 2\nFull original 2",
            }
            body = "# VR walkthrough\n\nApplicable scenarios: Indoor video.\n\n## Coordinate video and overlays\n"
            coverage = [{"id": i, "section": "Coordinate video and overlays", "retained": i}
                        for i in payload["inputs"]]
            return json.dumps({"notes": [{
                "markdown": body, "coverage": coverage[:1] if missing_coverage else coverage,
            }]})

    if missing_coverage:
        with pytest.raises(MethodologyOutputError, match="Topic composition did not complete"):
            await merge_experience_topics(Model(), name="production", bundle=bundle)
    else:
        [group] = await merge_experience_topics(Model(), name="production", bundle=bundle)
        assert group["paths"] == paths[:2]
        assert group["markdown"].startswith("# VR walkthrough")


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
