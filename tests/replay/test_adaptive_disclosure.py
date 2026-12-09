import pytest

from team_replay import execution
from team_replay.hooks import AgentObservation, ReplayContext, ReplayTreatment
from team_replay.judging import plan_user_followup, render_user_feedback
from team_replay.policy import normalize_checklist_report

CHECKS = [{"id": f"D{i}", "kind": "output", "text": text} for i, text in enumerate(
    ("交付视频", "三维产品外观统一", "界面可读", "展示状态前后变化", "点击音对应动作", "保留旁白", "人物展示真实使用"),
    1,
)]
GROUPED = "把外观、界面、状态、点击声、旁白和人物场景一起改好。"


def test_replay_can_disclose_six_coherent_items_together_and_one_on_the_next_turn(monkeypatch):
    prompts, received = [], []

    class Session:
        def send(self, prompt):
            prompts.append(prompt)
            return AgentObservation(f"交付版本 {len(prompts)}")

        def close(self):
            pass

    def judge(**kwargs):
        problem_ids = set("D2 D3 D4 D5 D6 D7".split()) if len(prompts) == 1 else {"D5"} if len(prompts) == 2 else set()
        return {"judge": "model", "items": [
            {"id": c["id"], "satisfied": c["id"] not in problem_ids, "evidence": kwargs["interactions"][0]["response"]}
            for c in CHECKS
        ]}

    def complete(**kwargs):
        payload = kwargs["payload"]
        assert payload["original_user_turns"]["turns"] == [
            {"turn": 1, "query": "做一段咖啡机广告。"}, {"turn": 4, "query": GROUPED},
        ]
        assert "marker" not in str(payload)
        assert payload["latest_response"] == f"交付版本 {len(prompts)}"
        assert len(payload["assessment"]) == 7
        if len(prompts) == 1:
            assert payload["already_disclosed_ids"] == []
            return {"ids": ["D2", "D3", "D4", "D5", "D6", "D7"], "source_turns": [4], "reason": "原用户一次提了六项"}
        assert len(payload["already_disclosed_ids"]) == 6
        return {"ids": ["D5"], "source_turns": [4], "reason": "新版本只差音效"}

    def feedback(**kwargs):
        items = kwargs["selected_items"]
        received.append([item["id"] for item in items])
        return "；".join(item["text"] for item in items)

    monkeypatch.setattr(
        execution, "plan_user_followup", lambda **kwargs: plan_user_followup(**kwargs, completion=complete)
    )
    case = {
        "query": "做一段咖啡机广告。", "checks": CHECKS,
        "replay": {"progressive_disclosure": {"batch_size": 1}},
        "provenance": {"evaluation_scope": "final_delivery", "session_snapshot": {"turns": [
            {"prompt_text": "做一段咖啡机广告。<user-prompt-submit-hook>marker"},
            {"prompt_text": "marker", "prompt_role": "tool"},
            {"prompt_text": "marker", "is_auto_continuation": True},
            {"prompt_text": GROUPED, "response_text": "marker"},
        ]}},
    }
    context = ReplayContext(request_id="adaptive", runtime_type="fake", treatment=ReplayTreatment("candidate", None),
                            materials=(), context_snapshot={}, timeout_seconds=30, source_session={})
    result = execution.run_branch(None, context, case, harness={}, max_interactions=0,
                                  judge=judge, feedback=feedback, session=Session())
    assert result["completed"]
    assert prompts[0] == case["query"]
    assert received == [["D2", "D3", "D4", "D5", "D6", "D7"], ["D5"]]
    assert result["disclosures"][0]["selection"]["source_turns"] == [4]
    assert len(prompts) == 3


def test_invalid_judge_plan_cannot_reveal_passed_checks_or_invent_source_turns():
    checklist = CHECKS[:2]
    report = normalize_checklist_report({"checklist_report": {"items": [
        {"id": "D1", "status": "passed", "evidence": "视频已交"},
        {"id": "D2", "status": "unassessed", "evidence": "缺可用画面"},
    ]}}, expected_checklist=checklist)
    calls = []

    def complete(**kwargs):
        calls.append(kwargs["payload"])
        if len(calls) == 1:
            return {"ids": ["D1", "D2", "D2"], "source_turns": [8], "reason": "错误引用"}
        assert "validation_error" in calls[-1]
        return {"ids": ["D2"], "source_turns": [1], "reason": "先补交画面"}

    def plan(completion):
        return plan_user_followup(harness={}, checklist=checklist, report=report,
                                  original=[{"turn": 1, "query": "原查验请求"}], initial_request="做广告",
                                  interactions=[], completion=completion)

    [selected], _ = plan(complete)
    assert selected["id"] == "D2" and selected["request_evidence"]
    with pytest.raises(ValueError, match="valid next user follow-up"):
        plan(lambda **_: {"ids": ["D1"], "source_turns": [1], "reason": "不应泄露"})


def test_judge_can_defer_unmet_checks_until_the_right_delivery_stage():
    report = normalize_checklist_report({"checklist_report": {"items": [
        {"id": item["id"], "satisfied": False, "evidence": "尚在初版阶段"} for item in CHECKS
    ]}}, expected_checklist=CHECKS)
    earlier = "先核对三维外观和界面可读性；定稿时再听音。"
    selected, _ = plan_user_followup(
        harness={}, checklist=CHECKS, report=report, original=[{"turn": 2, "query": earlier}],
        interactions=[{"prompt": "做广告", "response": "界面和三维初稿已交，等确认。"}],
        initial_request="做广告",
        completion=lambda **_: {"ids": ["D2", "D3"], "source_turns": [2], "reason": "先核对视觉初稿"},
    )
    assert [item["id"] for item in selected] == ["D2", "D3"]


def test_simulator_must_include_every_selected_item_in_one_natural_message():
    first, second = CHECKS[1:3]
    first_quote, second_quote = "机身外观保持一致", "把界面上的文字做清楚"
    attempts = []

    def complete(**kwargs):
        attempts.append(kwargs["payload"])
        if len(attempts) == 1:
            return {"message": f"请{first_quote}。", "coverage": [{"id": first["id"], "quote": first_quote},
                                                             {"id": second["id"], "quote": first_quote}]}
        return {"message": f"请{first_quote}，同时{second_quote}。", "coverage": [
            {"id": first["id"], "quote": first_quote}, {"id": second["id"], "quote": second_quote},
        ]}

    message = render_user_feedback(harness={}, response="初稿", positive_observations=[],
                                   selected_items=[first, second], disclosed_requirements=[], round_number=2,
                                   completion=complete)
    assert message == f"请{first_quote}，同时{second_quote}。"
    assert "validation_error" in attempts[1]
