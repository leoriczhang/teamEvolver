"""Current Candidate Cases summarize common patterns across Sessions."""
import json

import pytest

from team_skills.evolution.replay_case_synthesis import (
    SYNTHESIS_ATTEMPTS,
    CrossSessionCaseSynthesisError,
    LLMCrossSessionCaseSynthesizer,
    hydrate_cross_session_cases,
)
from team_skills.prompt_studio.catalog import build_stage_messages, get_prompt


def sessions():
    return [
        {
            "session_id": session_id,
            "_summary": f"Shared workflow evidence {index}",
            "_trajectory": "tool sequence",
            "turns": [{"turn_num": 1, "prompt_text": f"Task {index}", "response_text": "Done"}],
            "runtime": {"type": "agentshub"},
            "runtime_context": {"source_session_id": session_id},
        }
        for index, session_id in enumerate(("s1", "s2", "s3"), start=1)
    ]


class Model:
    def __init__(self):
        self.system = ""
        self.payload = {}

    async def chat(self, messages, **kwargs):
        self.system = messages[0]["content"]
        self.payload = json.loads(messages[1]["content"])
        if kwargs.get("trace_name") == "replay.historical_checklist_separation":
            return json.dumps({"leaked_check_ids": []})
        if kwargs.get("trace_name") == "replay.dataset_delivery_admission":
            return json.dumps({"real_task": True, "deliveries": [
                {"user_turn": turn["turn"], "reply_turn": turn["turn"],
                 "quote": turn["assistant"], "result": f"Delivered version {turn['turn']}"}
                for turn in self.payload["turns"] if turn["user"] and turn["assistant"]
            ]})
        if kwargs.get("trace_name") == "replay.historical_checklist":
            turns = self.payload["turns"]
            if "https://external.example" in turns["1"]["user"]:
                return json.dumps({"excluded": "requires_materials"})
            return json.dumps({
                "query": "Complete task with the third revision.",
                "request_sources": [{"turn": int(n), "quote": row["user"]} for n, row in turns.items()],
                "final_reply_turn": max(map(int, turns)),
                "checks": [{"turn": 1, "role": "user", "kind": "output", "evidence_mode": "text",
                            "quote": turns["1"]["user"], "text": "Complete task"}],
            })
        cases = []
        for index in range(2):
            cases.append({
                "name": f"Common pattern {index + 1}",
                "query": f"Please complete representative task {index + 1}",
                "checks": [
                    {"id": f"R{number + 1:02d}", "kind": "output", "text": f"Condition {number + 1}"}
                    for number in range(7)
                ],
                "source_session_ids": ["s1", "s2", "s3"],
                "evidence_window": "recent",
            })
        return json.dumps({"test_datasets": cases})


@pytest.mark.asyncio
async def test_synthesizes_exactly_two_cross_session_cases_with_six_to_eight_checks():
    model = Model()
    cases = await LLMCrossSessionCaseSynthesizer(model)(
        skill_name="demo",
        sessions=sessions(),
        candidate_skill={"description": "Demo", "content": "Reusable workflow"},
        evidence_context={"current_session_count": 3},
    )
    assert len(cases) == 2
    assert "至少 2 条不同 Session" in model.system
    assert all(len(case["checks"]) == 7 for case in cases)
    assert all(case["provenance"]["session_ids"] == ["s1", "s2", "s3"] for case in cases)
    assert all(case["provenance"]["synthesis_mode"] == "cross_session" for case in cases)
    assert all(case["provenance"]["session_snapshot"]["turns"] for case in cases)


@pytest.mark.asyncio
async def test_two_cases_can_freeze_distinct_runtimes_from_overlapping_evidence():
    records = sessions()
    for record in records[:2]:
        record["runtime"] = {"type": "managed-agents", "connection_id": "ma",
                             "agent_graph": {"entry_agent_id": record["session_id"]},
                             "environment": {"id": "env"}}
    records[2]["runtime"] = {"type": "managed-agents", "connection_id": "ma", "snapshot_missing": True}
    for record in records[:2]:
        for version in (2, 3):
            record["turns"].append({"prompt_text": f"Revise version {version}", "response_text": "",
                                    "messages": [{"role": "assistant", "content": f"Version {version} delivered"}]})
    cases = await LLMCrossSessionCaseSynthesizer(Model())(
        skill_name="demo", sessions=records, candidate_skill={},
        evidence_context={"require_distinct_runtime_sources": True},
    )
    assert {case["provenance"]["session_id"] for case in cases} == {"s1", "s2"}
    for case in cases:
        provenance = case["provenance"]
        assert provenance["session_ids"] == [provenance["session_id"]]
        assert provenance["baseline_mode"] == "original_session"
        assert case["query"] == "Complete task with the third revision."
        assert provenance["evaluation_scope"] == "final_delivery"
        assert provenance["source_runtime"]["agent_graph"]["entry_agent_id"] == provenance["session_id"]
        assert provenance["delivery_admission"]["verified_rounds"] == 3


@pytest.mark.asyncio
async def test_historical_synthesis_tries_next_session_when_method_source_requires_document():
    records = sessions()[:2]
    for record in records:
        record["runtime"] = {"type": "managed-agents"}
        record["turns"].extend(
            {"prompt_text": f"Request {i}", "response_text": f"Delivery {i}"} for i in (2, 3)
        )
    records[0]["turns"][0]["prompt_text"] = "Follow the brief at https://external.example/document"
    methods = [{"methodology_id": "m1", "evidence": [{"session_id": record["session_id"]} for record in records]}]
    cases = await LLMCrossSessionCaseSynthesizer(Model())(
        skill_name="demo", sessions=records, candidate_skill={},
        evidence_context={"corroborated_methodologies": methods, "require_methodology_coverage": True},
    )
    assert [case["provenance"]["session_id"] for case in cases] == ["s2"]


@pytest.mark.asyncio
async def test_historical_synthesis_excludes_three_requests_with_one_delivery():
    record = sessions()[0]
    record["runtime"] = {"type": "managed-agents"}
    record["turns"].extend([{"prompt_text": "Make another version"}, {"prompt_text": "Make a shorter version"}])
    with pytest.raises(CrossSessionCaseSynthesisError, match="three deliveries"):
        await LLMCrossSessionCaseSynthesizer(Model())(
            skill_name="demo", sessions=[record], candidate_skill={}, evidence_context={},
        )


@pytest.mark.asyncio
async def test_evolution_synthesis_uses_evidence_without_candidate_content():
    model = Model()
    cases = await LLMCrossSessionCaseSynthesizer(model)(
        skill_name="__no_skill__", sessions=sessions(), candidate_skill={},
        evidence_context={"current_session_count": 3, "experience_patterns": "Shared procedure evidence"},
    )
    assert len(cases) == 2
    assert "candidate_skill" not in model.payload
    assert model.payload["team_sop_evidence"]["context"]["experience_patterns"] == "Shared procedure evidence"
    assert "不得把候选内容或编辑结果当作需求证据" in model.system


@pytest.mark.asyncio
async def test_synthesis_covers_three_methods_instead_of_discarding_the_third():
    class ThreeMethodModel(Model):
        async def chat(self, messages, **kwargs):
            base = json.loads(await super().chat(messages, **kwargs))["test_datasets"][0]
            methods = self.payload["team_sop_evidence"]["context"]["corroborated_methodologies"]
            return json.dumps({"test_datasets": [
                {**base, "query": f"Representative task {m['methodology_id']}",
                 "methodology_id": m["methodology_id"]} for m in methods
            ]})

    model = ThreeMethodModel()
    methods = [{"methodology_id": f"method-{i}", "evidence": [{"session_id": s} for s in ("s1", "s2", "s3")]}
               for i in range(3)]
    cases = await LLMCrossSessionCaseSynthesizer(model)(skill_name="demo", sessions=sessions(), candidate_skill={},
        evidence_context={"corroborated_methodologies": methods, "require_methodology_coverage": True})
    assert len(cases) == 3
    assert {case["provenance"]["methodology_id"] for case in cases} == {m["methodology_id"] for m in methods}


def test_dataset_stage_preview_has_no_invented_candidate():
    messages = build_stage_messages("dataset_synthesis", sessions()[0], system_prompt="Use evidence")
    assert "candidate_skill" not in json.loads(messages[1]["content"])
    assert "candidate Skill" not in get_prompt("dataset_synthesis", {})["variables"]


def test_rejects_a_case_supported_by_only_one_session():
    raw = [{
        "case_id": "one",
        "query": "Task",
        "checks": [
            {"id": f"R{number + 1:02d}", "kind": "output", "text": f"Condition {number + 1}"}
            for number in range(7)
        ],
        "provenance": {"session_ids": ["s1"]},
    }] * 2
    with pytest.raises(CrossSessionCaseSynthesisError, match="at least two"):
        hydrate_cross_session_cases(raw, sessions(), skill_name="demo")


@pytest.mark.asyncio
async def test_methodology_replay_rejects_unrelated_sources_and_prefers_complete_snapshot():
    records = sessions()
    records[0]["runtime"] = {"type": "managed-agents", "connection_id": "ma", "snapshot_missing": True}
    records[1]["runtime"] = {"type": "managed-agents", "connection_id": "ma",
                             "agent_graph": {"entry_agent_id": "entry"}, "environment": {"id": "env"}}
    generated = json.loads(await Model().chat([
        {"content": ""}, {"content": "{}"},
    ]))["test_datasets"]
    raw = [{
        "case_id": f"demo-{number}", "query": row["query"], "checks": row["checks"],
        "provenance": {"session_ids": row["source_session_ids"], "methodology_id": "method-1"},
    } for number, row in enumerate(generated)]
    methods = [{"methodology_id": "method-1", "evidence": [{"session_id": "s1"}, {"session_id": "s2"}]}]
    with pytest.raises(CrossSessionCaseSynthesisError, match="supporting its methodology_id"):
        hydrate_cross_session_cases(raw, records, skill_name="demo", methodologies=methods)
    for case in raw:
        case["provenance"]["session_ids"].remove("s3")
    cases = hydrate_cross_session_cases(raw, records, skill_name="demo", methodologies=methods)
    assert {case["provenance"]["session_id"] for case in cases} == {"s2"}
    methods.append({"methodology_id": "method-2", "evidence": [{"session_id": "s1"}, {"session_id": "s2"}]})
    with pytest.raises(CrossSessionCaseSynthesisError, match="cover every methodology"):
        hydrate_cross_session_cases(raw, records, skill_name="demo", methodologies=methods,
                                    require_methodology_coverage=True)
    raw[-1]["provenance"]["methodology_id"] = "method-2"
    cases = hydrate_cross_session_cases(raw, records, skill_name="demo", methodologies=methods,
                                        require_methodology_coverage=True)
    assert [case["provenance"]["methodology_id"] for case in cases] == ["method-1", "method-2"]


class CorrectingModel(Model):
    def __init__(self, *, always_invalid=False, invalid_source=False):
        super().__init__()
        self.contexts = []
        self.always_invalid = always_invalid
        self.invalid_source = invalid_source

    async def chat(self, messages, **kwargs):
        result = json.loads(await super().chat(messages, **kwargs))
        self.contexts.append(self.payload["team_sop_evidence"]["context"])
        if self.always_invalid or len(self.contexts) == 1:
            if self.invalid_source:
                for case in result["test_datasets"]:
                    case["source_session_ids"] = ["s1", "invented-session"]
            else:
                # An unavailable file invalidates one generated Case. The
                # generic synthesizer still returns the other valid Case.
                result["test_datasets"][1]["query"] = "Read /missing/source.csv and analyze it"
        return json.dumps(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_source", [False, True])
async def test_repairs_incomplete_or_ungrounded_cases_without_changing_evidence(invalid_source):
    model = CorrectingModel(invalid_source=invalid_source)
    evidence = {"experience_patterns": "Frozen evidence", "current_session_count": 3}
    cases = await LLMCrossSessionCaseSynthesizer(model)(
        skill_name="demo", sessions=sessions(), candidate_skill={}, evidence_context=evidence,
    )
    assert len(cases) == 2
    assert len(model.contexts) == 2
    feedback = model.contexts[1]["dataset_validation_feedback"]
    assert feedback["valid_case_count"] == (2 if invalid_source else 1)
    assert feedback["error"]
    assert "same evidence" in feedback["instruction"]
    assert model.contexts[1]["experience_patterns"] == "Frozen evidence"
    assert "dataset_validation_feedback" not in evidence
    assert "candidate_skill" not in model.payload
    assert all(case["provenance"]["session_ids"] == ["s1", "s2", "s3"] for case in cases)


@pytest.mark.asyncio
async def test_exhausted_corrections_fail_without_padding_or_weakening_case_contract():
    model = CorrectingModel(always_invalid=True)
    with pytest.raises(CrossSessionCaseSynthesisError, match="received 1"):
        await LLMCrossSessionCaseSynthesizer(model)(
            skill_name="demo", sessions=sessions(), candidate_skill={}, evidence_context={},
        )
    assert len(model.contexts) == SYNTHESIS_ATTEMPTS
