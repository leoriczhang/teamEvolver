import json

import pytest

from team_replay.datasets.delivery_admission import admit_delivery_session
from team_replay.datasets.historical import HistoricalSourceExcluded, historical_case


@pytest.mark.asyncio
@pytest.mark.parametrize("defect", [None, "same_reply", "invented_quote", "tool_test", "automatic"])
async def test_delivery_admission_requires_three_distinct_real_rounds(defect):
    source = {"turns": [
        {"prompt_text": f"Make version {i}", "response_text": "",
         "is_auto_continuation": defect == "automatic" and i == 3,
         "messages": [{"role": "assistant", "content": f"Here is version {i}"}]}
        for i in range(1, 4)
    ]}

    class Model:
        async def chat(self, messages, **kwargs):
            rows = [{"user_turn": i, "reply_turn": i, "quote": f"Here is version {i}", "result": f"v{i}"}
                    for i in range(1, 4)]
            if defect == "same_reply":
                rows[1].update(reply_turn=3, quote="Here is version 3")
            if defect == "invented_quote":
                rows[2]["quote"] = "Not in the transcript"
            return json.dumps({"real_task": defect != "tool_test", "deliveries": rows})

    result = await admit_delivery_session(Model(), source)
    assert (result and result["verified_rounds"]) == (3 if defect is None else None)


@pytest.mark.asyncio
async def test_historical_checklist_validates_structured_assistant_delivery():
    source = {"session_id": "s1", "turns": [
        {"prompt_text": "Write review criteria", "response_text": "",
         "messages": [{"role": "assistant", "content": "Keep the subject in frame for six seconds."}]},
    ]}

    class Model:
        async def chat(self, messages, **kwargs):
            if kwargs.get("trace_name") == "replay.historical_checklist_separation":
                return json.dumps({"leaked_check_ids": []})
            turns = json.loads(messages[1]["content"])["turns"]
            return json.dumps({
                "query": turns["1"]["user"],
                "request_sources": [{"turn": 1, "quote": turns["1"]["user"]}], "final_reply_turn": 1,
                "checks": [{"kind": "output", "text": "Retain a stable view", "evidence_mode": "text",
                            "turn": 1, "role": "assistant", "quote": turns["1"]["assistant"]}],
            })

    case = await historical_case(Model(), source, "demo")
    assert case["provenance"]["checklist_sources"]["H01"]["quote"] == "Keep the subject in frame for six seconds."


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", [
    "text", "photos", "missing_upload", "document", "fake_quote", "trajectory", "public_podcast", "truncated_url",
    "public_with_scratch", "shared_project", "leaked_check",
    "unverified_office_doc",
])
async def test_historical_case_admits_self_contained_final_output_checks(scenario):
    source = {"session_id": "s1", "turns": [
        {"prompt_text": "Draft an announcement for the concert", "response_text": "First draft"},
        {"prompt_text": "Make it suitable for families", "response_text": "Second draft"},
        {"prompt_text": "Include free admission", "response_text": "Final family announcement with free admission"},
    ]}
    if scenario == "photos":
        source["source_materials"] = [{"path": "uploads/example.jpg"}]
    if scenario == "missing_upload":
        source["runtime"] = {"materials_missing": [{"reason": "bytes unavailable"}]}
    if scenario == "document":
        source["turns"][0]["prompt_text"] = "Draft an announcement based on https://example.org/docx/example"
    if scenario == "unverified_office_doc":
        source["turns"][0]["prompt_text"] += " using the brief at https://team.larkoffice.com/docx/example"
    podcast = "https://example.org/podcasts/episode-12"
    if scenario in {"public_podcast", "truncated_url", "public_with_scratch"}:
        source["turns"][0]["prompt_text"] += f" using the public podcast at {podcast}"
    if scenario in {"public_with_scratch", "shared_project"}:
        source["runtime"] = {"materials_missing": [{"resource_type": "tos", "reason": "not archived"}]}

    class Model:
        async def chat(self, messages, **kwargs):
            if kwargs.get("trace_name") == "replay.historical_checklist_separation":
                payload = json.loads(messages[1]["content"])
                assert payload["checks"][0]["id"] == "H01"
                return json.dumps({"leaked_check_ids": ["H01"] if scenario == "leaked_check" else []})
            assert scenario not in {"photos", "missing_upload"}
            if scenario == "document":
                return json.dumps({"excluded": "requires_materials"})
            result = {
                "query": "Write a family-friendly concert announcement that states admission is free.",
                "request_sources": [{"turn": 1, "quote": "concert"}, {"turn": 2, "quote": "families"},
                                    {"turn": 3, "quote": "invented" if scenario == "fake_quote" else "free admission"}],
                "final_reply_turn": 3,
                "checks": [{"kind": "trajectory" if scenario == "trajectory" else "output",
                            "text": "The final announcement states admission is free.", "evidence_mode": "text",
                            "turn": 3, "role": "user", "quote": "free admission"}],
            }
            if scenario in {"public_podcast", "truncated_url", "public_with_scratch"}:
                link = podcast[:-1] if scenario == "truncated_url" else podcast
                result["query"] += f" Use the public episode at {link}."
                result["public_input_urls"] = [link]
            if scenario == "public_with_scratch":
                result["requires_shared_storage_inputs"] = False
            return json.dumps(result)

    if scenario in {"photos", "missing_upload", "document", "shared_project", "unverified_office_doc"}:
        with pytest.raises(HistoricalSourceExcluded, match="requires_materials"):
            await historical_case(Model(), source, "demo")
        return
    if scenario in {"fake_quote", "trajectory"}:
        with pytest.raises(ValueError, match="missing verified"):
            await historical_case(Model(), source, "demo")
        return
    if scenario == "truncated_url":
        with pytest.raises(ValueError, match="Public material URL"):
            await historical_case(Model(), source, "demo")
        return
    if scenario == "leaked_check":
        with pytest.raises(ValueError, match="discloses hidden Checklist"):
            await historical_case(Model(), source, "demo")
        return
    case = await historical_case(Model(), source, "demo")
    assert case["query"].startswith("Write a family-friendly concert announcement that states admission is free.")
    if scenario in {"public_podcast", "public_with_scratch"}:
        assert podcast in case["query"] and case["provenance"]["public_input_urls"] == [podcast]
    if scenario == "public_with_scratch":
        assert case["provenance"]["source_runtime"]["materials_missing"] == []
        assert case["provenance"]["session_snapshot"]["runtime"]["materials_missing"]
    assert case["provenance"]["session_snapshot"] == source
    assert case["provenance"]["evaluation_scope"] == "final_delivery"
    assert case["provenance"]["final_reply_turn"] == 3
    assert case["replay"]["progressive_disclosure"]["enabled"] is True
