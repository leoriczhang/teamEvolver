"""Exercise actual PG history, API transitions and command snapshots without an external LLM."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

from session_ingestion.commands import accept
from session_ingestion.schemas import IngestionTaskPayload
from team_skills.evolution.repository import EvolutionRepository
from team_skills.prompt_studio.catalog import effective_prompt, get_prompt, pin_prompts, stage_call_options
from teamEvolver.config_runtime import ConfigRepository
from teamEvolver.prompt_runtime import prompt_context, selected
from tests.support.app import H, _login, _pod
from tests.support.postgres import _run


def test_output_length_defaults_to_64k_unless_tenant_or_stage_sets_a_limit():
    stage = "analyze_trace_badcase"
    assert get_prompt(stage, {})["default_max_tokens"] == stage_call_options(stage, {})["max_tokens"] == 65_536
    config = {"model": {"max_tokens": 32_768}, "stage_settings": {stage: {"max_tokens": 16_384}}}
    assert get_prompt(stage, config)["default_max_tokens"] == 32_768
    assert stage_call_options(stage, config)["max_tokens"] == 16_384
    assert stage_call_options("merge", config)["max_tokens"] == 32_768


def test_versions_survive_switches_and_are_independent(pg_env, tmp_path, monkeypatch):
    path = "/api/skill-evolution/prompts/experience_manual"
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)

        def save(**patch):
            revision = client.get(path, headers=H).json()["revision"]
            response = client.put(path, headers=H, json={"expected_revision": revision, **patch})
            assert response.status_code == 200, response.text
            return response.json()

        first = save(prompt="B")
        assert first["active_version"] == 1 and date.fromisoformat(first["versions"][0]["name"])
        second = save(prompt="C", version_name="新策略")
        assert second["active_version"] == 2
        accepted = client.post("/api/skill-evolution/trigger", headers=H, json={})
        assert accepted.status_code == 202
        job = accepted.json()["job_id"]
        stale = client.put(path, headers=H, json={"prompt": "D", "expected_revision": first["revision"]})
        assert stale.status_code == 409
        assert client.put(path, headers=H, json={"use_version": 99}).status_code == 400
        assert save(use_version=1)["effective_prompt"] == "B"
        renamed = save(version_name="原策略")
        assert renamed["versions"] == [{"version": 2, "name": "新策略", "body": "C"},
                                      {"version": 1, "name": "原策略", "body": "B"}]
        default = save(use_version=0)
        assert default["effective_prompt"] == default["default_prompt"] and default["versions"] == renamed["versions"]
        assert save(prompt="D")["active_version"] == 3
        other = client.put(path.replace("experience_manual", "analyze_session"), headers=H, json={"prompt": "A"})
        assert other.json()["active_version"] == 1
        assert client.get(path, headers={"X-Tenant-Id": "alpha"}).json()["versions"] == []
        command = _run(pg_env, "default", lambda conn: EvolutionRepository(pg_env.tx).command(conn, job))
        snapshot = command["payload"]["config"]["prompt_snapshot"]["experience_manual"]
        assert snapshot["version"] == 2 and snapshot["text"] == "C"
        view = client.get(f"/api/skill-evolution/jobs/{job}/result", headers=H).json()
        assert view["pinned_prompts"]["experience_manual"] == {"version": 2, "sha256": snapshot["sha256"]}


def test_builtin_snapshot_survives_upgrade_and_legacy_override_has_v1(monkeypatch):
    from team_skills.prompt_studio.catalog import _STAGE_CATALOG
    frozen = pin_prompts({"prompt_overrides": {"experience_manual": "旧配置"}})
    old = frozen["prompt_snapshot"]["analyze_session"]
    assert old["version"] == 0 and len(old["sha256"]) == 64
    assert frozen["prompt_snapshot"]["experience_manual"]["version"] == 1
    monkeypatch.setitem(_STAGE_CATALOG["analyze_session"], "default", "new release")
    with prompt_context(frozen):
        assert effective_prompt("analyze_session") == old["text"]
        assert selected("experience_manual", "new release") == "旧配置"


def test_reset_keeps_preupgrade_override_and_model_settings(pg_env, tmp_path, monkeypatch):
    repo = ConfigRepository(pg_env.tx)
    stage = "analyze_session"

    async def seed(conn):
        row = await repo.read_tenant_module(conn, "skills")
        await repo.write_tenant_module(conn, module="skills", expected_revision=row.revision,
                                       config={**row.config, "prompt_overrides": {stage: "before upgrade"},
                                               "stage_settings": {stage: {"temperature": 0.7}}})

    _run(pg_env, "default", seed)
    with _pod(pg_env, tmp_path, monkeypatch, pod="legacy") as client:
        _login(client, bootstrap=True)
        url = f"/api/skill-evolution/prompts/{stage}"
        detail = client.get(url, headers=H).json()
        assert detail["active_version"] == 1
        reset = client.post(url + "/reset", headers=H, json={"prompt_only": True}).json()
        assert reset["active_version"] == 0 and reset["temperature"] == 0.7
        assert client.put(url, headers=H, json={"use_version": 1}).json()["effective_prompt"] == "before upgrade"


def test_session_trace_worker_sends_version_from_intake_after_switch(pg_env, tmp_path, monkeypatch):
    from teamEvolver.app import build_role_services
    from teamEvolver.config import TeamEvolverConfig

    llm = SimpleNamespace(chat=AsyncMock(return_value='{"traces":[{"trace_id":"t1","turn_num":1,'
                                                       '"is_badcase":false,"problem_type":"other",'
                                                       '"problem_description":""}]}'))
    monkeypatch.setattr("team_skills.evolution.model.model_for", AsyncMock(return_value=llm))
    services = build_role_services(role="worker", tx=pg_env.tx, config=TeamEvolverConfig())
    stage = "analyze_trace_badcase"
    session = {"turns": [{"trace_id": "t1", "prompt_text": "check", "response_text": "ok"}]}
    with _pod(pg_env, tmp_path, monkeypatch, pod="intake") as client:
        _login(client, bootstrap=True)
        path = f"/api/skill-evolution/prompts/{stage}"
        assert client.put(path, headers=H, json={"prompt": "First template."}).json()["active_version"] == 1
        received = pg_env.tx.pool.run(accept(
            services, tenant_id="default", source="push", external_id="trace", user_id="u", account_id="",
            session=session,
        ))
        assert client.put(path, headers=H, json={"prompt": "Second template."}).json()["active_version"] == 2
    deps = services.extras["session_ingestion"]
    raw = deps.payloads.get_payload_json(f"ingest/default/{received.ingestion_id}.json")
    payload = IngestionTaskPayload.from_json(raw)
    assert payload.prompt_config["prompt_snapshot"][stage]["version"] == 1
    pg_env.tx.pool.run(deps.stage_runner.trace_analyze(session, payload=payload))
    messages = llm.chat.await_args.args[0]
    assert messages[0]["content"].startswith("First template.")
