"""Long real-runtime trajectories must reach assessment without overflowing it."""
import copy
import json

import pytest

from team_replay.judging import judge_checklist, render_user_feedback


def test_feedback_rewrites_internal_terms_without_losing_product_field_names():
    attempts = []

    def completion(**kwargs):
        payload = kwargs["payload"]
        attempts.append(payload)
        if len(attempts) == 1:
            return {"message": "请完成 checklist 中要求的回读"}
        assert payload["initial_request"] == "只审查并记录，不要发布。"
        assert payload["validation_error"] == "user simulator leaked evaluation terminology"
        return {"message": "请完整回读记录，并核对 candidate_video 字段。",
                "coverage": [{"id": "T03", "quote": "完整回读记录"}]}

    message = render_user_feedback(
        harness={}, response="已经写入验收记录", initial_request="只审查并记录，不要发布。",
        positive_observations=[], selected_items=[{"id": "T03", "text": "完整回读记录"}],
        disclosed_requirements=[], round_number=2, completion=completion,
    )
    assert message == "请完整回读记录，并核对 candidate_video 字段。"


def test_judge_retries_wrong_requirement_ids_using_the_same_evidence():
    payloads = []

    def completion(**kwargs):
        payloads.append(kwargs["payload"])
        return {"items": [{"id": "wrong" if len(payloads) == 1 else "R1",
                           "satisfied": True, "evidence": "Read returned complete JSON"}],
                "all_satisfied": True, "positive_observations": []}

    report = judge_checklist(harness={}, checklist=[{"id": "R1", "text": "Read the complete record"}],
                             interactions=[], messages=[], artifacts=[], completion=completion)
    assert report["all_satisfied"] and payloads[0] == payloads[1]


def test_long_trace_is_read_completely_and_contradictions_reach_final_judge():
    messages = [{"role": "tool", "content": "x" * 45000} for _ in range(30)]
    messages[-1]["content"] += "\nFINAL VIDEO FAILED TO DECODE"
    before = copy.deepcopy(messages)
    source_parts = []

    def completion(**kwargs):
        payload = kwargs["payload"]
        assert len(json.dumps(payload, ensure_ascii=False)) < 180000, "model context overflow"
        if "segments" in payload:
            text = "".join(s["text"] for s in payload["segments"])
            source_parts.append((payload["chunk_index"], text))
            quote = "FINAL VIDEO FAILED TO DECODE"
            selected = payload["segments"][-2:] if quote in text else []
            return {"selections": [{"requirement_id": "R1", "segment_id": s["segment_id"]} for s in selected]}
        excerpts = "".join(q["quote"] for c in payload["messages"]["chunks"] for q in c["quotes"])
        assert "FINAL VIDEO FAILED TO DECODE" in excerpts
        return {"items": [{"id": "R1", "satisfied": False, "evidence": "Final decode failed"}],
                "all_satisfied": False, "positive_observations": []}

    report = judge_checklist(
        harness={}, checklist=[{"id": "R1", "text": "Video decodes", "kind": "output"}],
        interactions=[{"prompt": "create a video", "response": "done"}],
        messages=messages, artifacts=[], completion=completion,
    )
    assert report["judge"] == "model", report.get("error", report)
    assert not report["all_satisfied"]
    assert messages == before
    assert "".join(text for _, text in sorted(source_parts)) == json.dumps(messages, ensure_ascii=False)


def test_unverifiable_selection_cannot_become_passing_evidence():
    def completion(**kwargs):
        if "segments" in kwargs["payload"]:
            return {"selections": [{"requirement_id": "R1", "segment_id": 1000000}]}
        return {"items": [{"id": "R1", "satisfied": True, "evidence": "fabricated success"}],
                "all_satisfied": True, "positive_observations": []}

    report = judge_checklist(
        harness={}, checklist=[{"id": "R1", "text": "Video decodes", "kind": "output"}],
        interactions=[], messages=[{"role": "tool", "content": "x" * 200000}],
        artifacts=[], completion=completion,
    )
    assert report["judge"] == "unavailable" and not report["all_satisfied"]
    assert "selection" in report["error"]


def test_json_mode_overflow_keeps_verified_contradictions_and_retries_invalid_references():
    def completion(**kwargs):
        payload = kwargs["payload"]
        if "segments" in payload:
            if payload["chunk_index"] == 1 and "上次响应不符合格式" not in kwargs["system"]:
                return {"selections": [{"requirement_id": "R1", "segment_id": -1}]}
            if payload["chunk_index"] != 1:
                return {"selections": []}
            return {"selections": [
                {"requirement_id": "R1", "segment_id": segment_id} for segment_id in range(7)
            ]}
        chunks = payload["messages"]["chunks"]
        assert len(chunks[1]["quotes"]) == 7
        assert "FINAL VIDEO FAILED TO DECODE" in chunks[1]["quotes"][6]["quote"]
        return {"items": [{"id": "R1", "satisfied": False, "evidence": "Final decode failed"}],
                "all_satisfied": False, "positive_observations": []}

    report = judge_checklist(
        harness={}, checklist=[{"id": "R1", "text": "Video decodes", "kind": "output"}],
        interactions=[], messages=[{"role": "tool", "content": "x" * 63100 + "FINAL VIDEO FAILED TO DECODE"}],
        artifacts=[], completion=completion,
    )
    assert report["judge"] == "model" and not report["all_satisfied"]


@pytest.mark.parametrize("handoff_complete", [True, False])
def test_missing_material_only_blocks_an_unfinished_requirement(handoff_complete):
    report = judge_checklist(
        harness={}, checklist=[{"id": "R1", "text": "Document the missing logo", "kind": "output"}],
        interactions=[], messages=[], artifacts=[],
        completion=lambda **_: {
            "items": [{"id": "R1", "satisfied": handoff_complete, "evidence": "Logo absent from uploads"}],
            "all_satisfied": handoff_complete, "positive_observations": [],
            "external_blocked": True, "blocking_conditions": ["Logo absent from uploads"],
        },
    )
    assert report["judge"] == "model"
    assert report["external_blocked"] is (not handoff_complete)
    assert bool(report["blocking_conditions"]) is (not handoff_complete)
