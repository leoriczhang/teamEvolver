"""Stage edits reach the real Prompt editor and independent Case synthesis."""
import copy
import json

import pytest

from team_skills.evolution.prompt_context import prompt_context
from team_skills.evolution.prompt_studio import (
    list_prompts,
    pipeline_graph,
)
from team_skills.evolution.prompt_test import run_stage_test
from team_skills.evolution.replay_case_synthesis import LLMCrossSessionCaseSynthesizer
from team_skills.execution.contracts import plan_for, validate_profile
from team_skills.execution.editor import EDITOR_PROTOCOL
from team_skills.execution.planner import propose_prompt
from tests.support.app import H, _login, _pod
from tests.support.execution import profile_raw
from tests.support.execution_feedback import analyzed_source


def context():
    raw = profile_raw()
    profile = validate_profile(raw)
    return {"execution_profile_id": raw["profile_id"], "allowed_modules": ["prompt"],
            "baseline_execution_plan": plan_for(profile, profile["components"])}


class SkipEditor:
    def __init__(self):
        self.messages = None
        self.options = None

    async def chat(self, messages, **options):
        self.messages, self.options = copy.deepcopy(messages), options
        return json.dumps({"type": "plan", "action_candidate": "skip", "rationale": "Inspect stage input"})


def test_prompt_graph_has_editable_live_stages_and_parallel_case_generation():
    graph = pipeline_graph(module="prompt")
    editable = {node["prompt_id"] for node in graph["nodes"] if node.get("prompt_id")}
    assert editable == {item["id"] for item in list_prompts(module="prompt")}
    assert "evolve_prompt" in editable and "evolve_skill" not in editable
    edges = {(edge["from"], edge["to"]) for edge in graph["edges"]}
    assert {("group", "evolve_prompt"), ("group", "prompt_dataset_synthesis"),
            ("evolve_prompt", "validate"), ("prompt_dataset_synthesis", "validate")} <= edges
    assert "evolve_prompt" not in {item["id"] for item in list_prompts()}


@pytest.mark.asyncio
async def test_saved_prompt_editor_instruction_and_model_options_reach_real_loop():
    model = SkipEditor()
    settings = {"prompt_overrides": {"evolve_prompt": "Inspect this business Evidence."},
                "stage_settings": {"evolve_prompt": {"model": "editor-model", "max_tokens": 4096,
                                                      "temperature": 0.15}}}
    with prompt_context(settings):
        result = await propose_prompt(model, sessions=[analyzed_source()], context=context())
    assert result["action"] == "skip"
    assert model.messages[0]["content"].startswith("Inspect this business Evidence.")
    assert EDITOR_PROTOCOL in model.messages[0]["content"]
    assert model.options["model"] == "editor-model"
    assert model.options["max_tokens"] == 4096
    assert model.options["temperature"] == 0.15


@pytest.mark.asyncio
async def test_editor_stage_probe_uses_supplied_frozen_profile_and_unsaved_instruction():
    model = SkipEditor()
    settings = {"prompt_overrides": {"evolve_prompt": "Previously saved instruction"}}
    original = copy.deepcopy(settings)
    result = await run_stage_test(
        "evolve_prompt", analyzed_source(), system_prompt="Unsaved instruction",
        llm_factory=lambda: model, config=settings, evolution_context=context(),
    )
    assert result["system_prompt"].startswith("Unsaved instruction")
    assert json.loads(result["user_message"])["execution_plan"]["binding"]["profile_id"] == "instructor"
    assert json.loads(result["output"])["action"] == "skip"
    assert result["rounds"][0]["type"] == "plan_skip"
    assert settings == original


@pytest.mark.asyncio
async def test_host_case_synthesizer_uses_saved_stage_without_provider_monkeypatches():
    class CaseModel:
        async def chat(self, messages, **options):
            self.messages, self.options = messages, options
            return json.dumps({"test_datasets": [
                {"name": f"Pattern {number}", "query": f"Recorded task {number}",
                 "checks": [{"id": f"R{index}", "kind": "output", "text": f"Condition {index}"}
                            for index in range(6)],
                 "source_session_ids": ["source-one", "source-two"], "evidence_window": "recent"}
                for number in range(2)
            ]})

    settings = {"prompt_overrides": {"dataset_synthesis": "Skill cases {case_count}",
                                     "prompt_dataset_synthesis": "Business cases {case_count}"},
                "stage_settings": {"prompt_dataset_synthesis": {"model": "case-model"}}}
    sessions = [{"session_id": name, "turns": [{"turn_num": 1, "prompt_text": "Task",
                                               "response_text": "Answer"}]}
                for name in ("source-one", "source-two")]
    prompt_model, skill_model = CaseModel(), CaseModel()
    with prompt_context(settings):
        prompt_cases = await LLMCrossSessionCaseSynthesizer(prompt_model)(
            skill_name="__prompt__", sessions=sessions, candidate_skill={},
            evidence_context={"execution_profile_id": "instructor"},
        )
        await LLMCrossSessionCaseSynthesizer(skill_model)(
            skill_name="demo", sessions=sessions, candidate_skill={}, evidence_context={},
        )
    assert len(prompt_cases) == 2
    assert prompt_model.messages[0]["content"].startswith("Business cases 2")
    assert skill_model.messages[0]["content"].startswith("Skill cases 2")
    assert prompt_model.options["stage_id"] == "prompt_dataset_synthesis"
    assert prompt_model.options["model"] == "case-model"


@pytest.mark.postgres
def test_prompt_stage_api_saves_and_resets_independently_of_skill_stage(pg_env, tmp_path, monkeypatch):
    with _pod(pg_env, tmp_path, monkeypatch, pod="prompt-studio") as client:
        _login(client, bootstrap=True)
        graph = client.get("/api/skill-evolution/pipeline?module=prompt", headers=H)
        assert graph.status_code == 200
        assert any(node["id"] == "evolve_prompt" for node in graph.json()["nodes"])
        assert client.get("/api/skill-evolution/pipeline?module=unknown", headers=H).status_code == 400
        prompts = client.get("/api/skill-evolution/prompts?module=prompt", headers=H).json()["prompts"]
        assert "evolve_prompt" in {item["id"] for item in prompts}
        skill = client.get("/api/skill-evolution/prompts/evolve_skill", headers=H).json()
        saved = client.put("/api/skill-evolution/prompts/evolve_prompt", headers=H,
                           json={"prompt": "Saved business editor", "model": "saved-model"})
        assert saved.status_code == 200 and saved.json()["effective_prompt"] == "Saved business editor"
        assert client.get("/api/skill-evolution/prompts/evolve_skill", headers=H).json() == skill
        assert client.post("/api/skill-evolution/prompts/evolve_prompt/test", headers=H,
                           json={"session_id": "source"}).status_code == 400
        reset = client.post("/api/skill-evolution/prompts/evolve_prompt/reset", headers=H)
        assert reset.status_code == 200 and not reset.json()["overridden"]
