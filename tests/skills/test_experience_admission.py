import json

import pytest

from team_skills.evolution.experience import distill
from team_skills.evolution.experience_admission import admitted_sessions
from team_skills.evolution.manual_experience import distill_selected
from team_skills.evolution.repository import evidence_projection
from teamEvolver.prompts.experience.distillation import ASSESS_USER_APPROVAL


def session(sid, *turns):
    return {"session_id": sid, "content_hash": sid,
            "turns": [{"prompt_text": t} if isinstance(t, str) else t for t in turns]}


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", [distill, distill_selected])
async def test_both_entry_points_use_model_approval_only_for_short_sessions(entry):
    calls = []

    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            if messages[0]["content"] == ASSESS_USER_APPROVAL:
                assert {row["session_id"] for row in payload["sessions"]} == {"praised", "too-short"}
                calls.append("approvals")
                return json.dumps({"approvals": [
                    {"session_id": "praised", "turn": 2, "quote": "地图可以定稿了"},
                    {"session_id": "too-short", "turn": 2, "quote": "不存在的评价"},
                    {"session_id": "too-short", "turn": 1, "quote": "绘制世界地图"},
                ]}, ensure_ascii=False)
            rows = payload.get("signals") or payload["turns"]
            calls.append(rows)
            return '{"notes":[]}'

    assert await entry(Model(), name="maps", published={"SKILL.md": b"# Maps"}, sessions=[
        session("praised", "做一张路线图", "谢谢，地图可以定稿了"),
        session("three", "制作区域地图", "先看预览", "保留图例"),
        session("too-short", "绘制世界地图", "谢谢"),
    ]) == []
    assert len(calls) == 2 and calls[0] == "approvals"
    texts = {row["user"] for row in calls[1]}
    assert {"谢谢，地图可以定稿了", "制作区域地图"} <= texts
    assert "绘制世界地图" not in texts


@pytest.mark.asyncio
async def test_automation_is_excluded_before_semantic_judgment():
    class Model:
        async def chat(self, messages, **kwargs):
            rows = json.loads(messages[1]["content"])["sessions"]
            by_id = {row["session_id"]: row["turns"] for row in rows}
            assert set(by_id) == {"automation", "polite", "negative"}
            assert [turn["text"] for turn in by_id["automation"]] == ["做一张路线图", "把标题改成两行"]
            return '{"approvals":[]}'

    assert await admitted_sessions(Model(), [
        session("automation", "做一张路线图", {"response_text": "初稿"},
                {"prompt_role": "system", "prompt_text": "任务仍在运行"},
                {"prompt_text": "系统续跑", "is_auto_continuation": True},
                "<system-reminder>Resume the workflow.</system-reminder>", "继续",
                "继续当前用户原先授权的任务。先核对已提交任务和已完成的产物。",
                "从当前会话的中断处继续原任务。复用已有素材。", "把标题改成两行"),
        session("polite", "画地图", "谢谢"),
        session("negative", "画地图", "这版做得很好？一点都不像地图"),
        session("opening", "做得很好是我们的视频标题"),
    ]) == {}


@pytest.mark.asyncio
async def test_historical_projection_preserves_automation_exclusion_and_admission():
    projection = evidence_projection(session(
        "history", "做一张路线图", {"prompt_text": "重新开始", "prompt_role": "system"},
        {"prompt_text": "先看预览", "response_text": "预览完成"}, "这版做的不错",
    ), retain_user_turns=True)
    assert [(t["turn"], t["preceding_response"]) for t in projection["_experience_user_inputs"]] == [
        (1, ""), (3, ""), (4, "预览完成"),
    ]

    async def unexpected_call(*args, **kwargs):
        pytest.fail("Three effective user turns should not require model approval")

    class Model:
        chat = unexpected_call

    assert list(await admitted_sessions(Model(), [projection])) == ["history"]


@pytest.mark.asyncio
async def test_unavailable_model_does_not_block_three_turn_sessions():
    class Model:
        async def chat(self, messages, **kwargs):
            raise TimeoutError

    assert list(await admitted_sessions(Model(), [
        session("short", "画地图", "这版做得很好"),
        session("three", "画地图", "加图例", "保留原尺寸"),
    ])) == ["three"]
