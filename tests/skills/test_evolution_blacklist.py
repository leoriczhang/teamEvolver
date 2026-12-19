import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from team_skills.evolution.experience.distillation import distill, distill_selected
from team_skills.evolution.stages.execute import evolve_skill_from_sessions
from team_skills.handlers import register_handlers
from team_skills.prompt_studio.catalog import pin_prompts
from teamEvolver.prompt_runtime import prompt_context
from teamEvolver.runtime.services import build_services
from teamEvolver.runtime.worker import process_once
from tests.support.app import H, _login, _pod
from tests.support.candidates import seed_candidate

STAGE = "evolution_blacklist"
SETTING = "evolution_blacklist_enabled"
RULE = "不要把单一客户的例外改成通用步骤。"
PROMPT = f"/api/skill-evolution/prompts/{STAGE}"
SETTINGS = "/api/skill-evolution/settings"
DRAFT = "/api/skill-evolution/blacklist/draft"


@pytest.mark.asyncio
async def test_frozen_shared_prompt_reaches_skill_and_both_experience_calls(monkeypatch):
    stages = ("evolve_skill", "experience_auto", "experience_manual")
    originals = {stage: f"Original {stage}" for stage in stages}
    config = {"prompt_overrides": {**originals, STAGE: RULE}, "prompt_active": {STAGE: 2}}
    disabled = pin_prompts(config, stages)
    enabled = pin_prompts({**config, SETTING: True}, stages)
    assert enabled["prompt_snapshot"][STAGE]["version"] == 2
    planner = AsyncMock()
    monkeypatch.setattr("team_skills.evolution.agent.runner.run_skill_agent", planner)
    sessions = [{"session_id": "s1", "turns": [
        {"prompt_text": "制作视频"}, {"prompt_text": "请补充片尾核对"}, {"prompt_text": "字幕已核对"},
    ]}]
    published = {"SKILL.md": b"# demo"}
    llm = SimpleNamespace(chat=AsyncMock(return_value='{"notes":[]}'))
    for snapshot, enabled_now in ((disabled, False), (enabled, True)):
        current = {**snapshot, SETTING: not enabled_now, "prompt_overrides": {STAGE: "later revision"}}
        with prompt_context(current):
            await evolve_skill_from_sessions(llm, "demo", sessions, None, [], bundle_contract={})
            await distill(llm, name="demo", sessions=sessions, published=published)
            await distill_selected(llm, name="demo", sessions=sessions, published=published)
        prompts = [planner.await_args.kwargs["system_prompt"], *[
            call.args[0][0]["content"] for call in llm.chat.await_args_list
        ]]
        for stage, text in zip(stages, prompts, strict=True):
            assert text.startswith(originals[stage])
            assert text.count(RULE) == int(enabled_now)
            assert "later revision" not in text
        llm.chat.reset_mock()


@pytest.mark.postgres
def test_rejection_round_trip_draft_and_feature_activation(pg_env, tmp_path, monkeypatch):
    cid = seed_candidate(pg_env)
    deferred = seed_candidate(pg_env, "later")
    model = SimpleNamespace(chat=AsyncMock(return_value=json.dumps({"prompt": RULE})))
    monkeypatch.setattr("team_skills.handlers.model_for", AsyncMock(return_value=model))
    services = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers())
    with _pod(pg_env, tmp_path, monkeypatch, pod="blacklist") as client:
        _login(client, bootstrap=True)
        path = f"/api/skill-candidates/{cid}"
        feedback = {"category": "unsuitable_approach", "reason": "只验证过一个客户。"}
        rejected = client.post(path + "/reject", headers=H, json={**feedback, "candidate_revision": 1})
        assert rejected.status_code == 200, rejected.text
        history = client.get(path + "/detail", headers=H).json()["feedback"]["history"]
        assert history[-1]["candidate_revision"] == 1 and history[-1]["rejection"] == feedback
        assert client.post(path + "/reject", headers=H).json()["feedback"]["history"] == history
        assert client.post(f"/api/skill-candidates/{deferred}/reject", headers=H, json={
            "category": "deferred", "reason": "下季度再看",
        }).status_code == 200
        base = client.get(PROMPT, headers=H).json()
        assert not client.get(SETTINGS, headers=H).json()["evolve"][SETTING]
        assert client.post(DRAFT, headers=H, json={"expected_revision": base["revision"] + 1}).status_code == 409
        draft_headers = {**H, "Idempotency-Key": "review-feedback"}
        accepted = client.post(DRAFT, headers=draft_headers, json={"expected_revision": base["revision"]})
        assert accepted.status_code == 202, accepted.text
        job = accepted.json()["job_id"]
        pg_env.tx.pool.run(process_once(services, owner_id="blacklist-test-worker"))
        view = client.get(f"/api/skill-evolution/jobs/{job}/result", headers=H).json()
        assert view["result"]["prompt"] == RULE
        assert view["result"]["sources"] == [{"candidate_id": cid, "candidate_revision": 1, "skill_name": "demo"}]
        provided = json.loads(model.chat.await_args.args[0][1]["content"])
        assert provided["rejections"][0]["feedback"] == feedback
        assert client.get(PROMPT, headers=H).json() == base

        saved = client.put(PROMPT, headers=H, json={"expected_revision": base["revision"], "prompt": RULE}).json()
        assert saved["active_version"] == 1
        replayed = client.post(DRAFT, headers=draft_headers, json={"expected_revision": base["revision"]})
        assert replayed.status_code == 202 and replayed.json()["job_id"] == job
        url = "/api/skill-evolution/prompts/experience_manual"
        assert RULE not in client.get(url, headers=H).json()["expanded_prompt"]
        enabled = client.put(SETTINGS, headers=H, json={
            "revision": saved["revision"], "evolve": {SETTING: True},
        })
        assert enabled.status_code == 200, enabled.text
        assert RULE in client.get(url, headers=H).json()["expanded_prompt"]
        queued = client.post("/api/skill-evolution/trigger", headers=H, json={})
        assert queued.status_code == 202
        turned_off = client.put(SETTINGS, headers=H, json={
            "revision": enabled.json()["revision"], "evolve": {SETTING: False},
        })
        assert turned_off.status_code == 200, turned_off.text
        assert RULE not in client.get(url, headers=H).json()["expanded_prompt"]
        job = queued.json()["job_id"]
        view = client.get(f"/api/skill-evolution/jobs/{job}/result", headers=H).json()
        assert view["evolution_blacklist"]["version"] == 1
        assert view["evolution_blacklist"] == view["pinned_prompts"][STAGE]
