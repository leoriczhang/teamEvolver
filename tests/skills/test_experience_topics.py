import json

import pytest

from team_skills.evolution.experience_topics import merge_experience_topics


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
        assert await merge_experience_topics(Model(), name="production", bundle=bundle) == []
    else:
        [group] = await merge_experience_topics(Model(), name="production", bundle=bundle)
        assert group["paths"] == paths[:2]
        assert group["markdown"].startswith("# VR walkthrough")
