"""A complete judge payload with an omitted closing brace remains usable."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from session_ingestion.stages import SessionStages
from team_skills.evolution.prompt_studio import get_prompt
from team_skills.evolution.prompt_test import run_stage_test
from team_skills.evolution.stages.analyze import SessionAnalysisError, analyze_session


def session():
    return {"session_id": "json-completion", "turns": [
        {"prompt_text": "完成交付", "response_text": "已核对交付", "tool_calls": [], "tool_results": []},
    ]}


class Client:
    model = "fixture"

    def __init__(self, judge):
        self.judge = judge

    async def chat(self, messages, **kwargs):
        return (
            '<classification>{"decision":"valuable","confidence":0.9,"reason":"证据完整"}</classification>'
            "<summary>工具证据与交付结果已核对。</summary>"
            f"<judge>{self.judge}</judge>"
        )


def test_complete_scores_with_missing_outer_brace_preserve_values_and_reasons():
    judge = {
        "task_completion": 0.3, "response_quality": 0.4, "efficiency": 0.5, "tool_usage": 0.5,
        "evolution_evidence": "none", "reasons": {"tool_usage": ["命令包含 {text} 和 [value]。"]},
    }
    current = session()
    asyncio.run(analyze_session(Client(json.dumps(judge, ensure_ascii=False)[:-1]), current))
    assert current["value_judge"]["decision"] == "valuable"
    assert current["_judge_scores"]["task_completion"] == 0.3
    assert current["_judge_scores"]["response_quality"] == 0.4
    assert current["_judge_scores"]["reasons"] == judge["reasons"]
    assert current["_judge_scores"]["source"] == "llm"


def test_reference_prompt_and_tags_survive_live_analysis_and_prompt_studio():
    ma_session_id = "sesn-20261126031232-wawcjh7oro"
    detail = get_prompt("analyze_session")
    addendum = detail["entity_reference_addendum"]
    assert "<skill>SkillName</skill>" in addendum
    assert "<candidate>CandidateID</candidate>" in addendum
    assert "<dataset>DatasetID</dataset>" in addendum
    assert "<case>DatasetID/CaseID</case>" in addendum
    assert "原始 ma_session_id" in addendum
    assert addendum in detail["expanded_prompt"] and addendum not in detail["effective_prompt"]

    class ReferenceClient(Client):
        async def chat(self, messages, **kwargs):
            assert messages[0]["content"].count(addendum) == 1
            assert messages[0]["content"].count("进化分析重点：用户需求与团队 SOP") == 1
            payload = json.loads(messages[1]["content"])
            assert payload["session_id"] == "session_ma_archived"
            assert payload["ma_session_id"] == ma_session_id
            return (
                '<classification>{"decision":"valuable","confidence":0.9,"reason":"证据完整"}</classification>'
                f"<summary>已核对 <session>{ma_session_id}</session>。</summary>"
                '<judge>{"task_completion":0.8,"response_quality":0.9,"efficiency":0.8,"tool_usage":0.9,'
                '"reasons":{"task_completion":["使用 <skill>demo</skill>。"]}}</judge>'
            )

    current = session()
    current["runtime"] = {"type": "managed-agents", "connection_id": "video"}
    current["runtime_context"] = {"source_session_id": ma_session_id, "formal_session_id": "session_ma_archived"}
    client = ReferenceClient(None)
    stages = SessionStages(None, None, lambda s: analyze_session(client, s), None)
    stages.previous = AsyncMock(return_value={"segments": [dict(current)]})
    asyncio.run(stages.analyze(current, payload=SimpleNamespace(ingestion_id="ingestion-1")))
    assert current["session_id"] == "json-completion"
    assert current["_summary"] == f"已核对 <session>{ma_session_id}</session>。"
    assert current["_judge_scores"]["reasons"]["task_completion"] == ["使用 <skill>demo</skill>。"]

    result = asyncio.run(run_stage_test(
        "analyze_session", {**session(), "session_id": "session_ma_archived",
                            "runtime": current["runtime"], "runtime_context": current["runtime_context"]},
        system_prompt="自定义分析规则", llm_factory=lambda: client,
    ))
    assert result["system_prompt"].startswith("自定义分析规则")
    assert f"<session>{ma_session_id}</session>" in result["output"]


@pytest.mark.parametrize("judge", [
    '{"task_completion":0.3,"response_quality":0.4,"efficiency":0.5',
    '{"task_completion":0.3,"response_quality":0.4,"efficiency":0.5,"tool_usage":',
    '{"task_completion":0.3,"response_quality":0.4,"efficiency":0.5,"tool_usage":0.5,"rationale":"unfinished',
    '{"task_completion":0.3,"response_quality":0.4,"efficiency":0.5,"tool_usage":0.5]',
])
def test_incomplete_values_or_strings_never_create_analysis_outputs(judge):
    current = session()
    with pytest.raises(SessionAnalysisError, match="judge"):
        asyncio.run(analyze_session(Client(judge), current))
    assert "_judge_scores" not in current
    assert "_summary" not in current
