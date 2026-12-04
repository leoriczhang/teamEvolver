import json
from unittest.mock import AsyncMock

import pytest

from team_skills.evolution.experience_scope import experience_checks
from teamEvolver.prompts.experience.maintenance import REVIEW_UPDATE


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_result", ["exact", "invalid", "malformed"])
async def test_only_uncited_experience_is_retried_and_valid_sibling_survives(retry_result):
    exact = "检查交付文件。"
    valid = {"id": "a", "scope": "owned", "basis": exact, "evidence": "supported"}
    uncited = {**valid, "id": "b", "basis": "核验交付文件。"}
    first = json.dumps({"checks": [valid, uncited]})
    retry = {"exact": {"checks": [{**valid, "id": "b"}]},
             "invalid": {"checks": [uncited]}, "malformed": {"checks": []}}[retry_result]
    llm = AsyncMock()
    llm.chat.side_effect = [first, json.dumps(retry)]
    payload = {
        "skill_md": f"# Film\n\n{exact}",
        "notes": [{"id": "a", "signal_ids": ["s1"]}, {"id": "b", "signal_ids": ["s2"]}],
        "evidence": {"s1": "first", "s2": "second"},
    }
    result = await experience_checks(llm, REVIEW_UPDATE, payload)

    assert result["a"] == valid
    assert result["b"]["scope"] == ("owned" if retry_result == "exact" else "unclear")
    assert result["b"]["evidence"] == ("supported" if retry_result == "exact" else "unsupported")
    messages = llm.chat.await_args_list[1].args[0]
    retry_payload = json.loads(messages[1]["content"])
    assert retry_payload["notes"] == [payload["notes"][1]]
    assert retry_payload["evidence"] == {"s2": "second"}
