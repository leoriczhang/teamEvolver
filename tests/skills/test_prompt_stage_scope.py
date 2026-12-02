"""Stage-test acceptance freezes the chosen Agent's targets and model settings."""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

from session_ingestion.queries import SessionQueries
from session_ingestion.schemas import session_payload_hash
from team_skills.evolution.repository import EvolutionRepository
from team_skills.handlers import register_handlers
from teamEvolver.config_runtime import ConfigRepository
from teamEvolver.runtime.services import build_services
from teamEvolver.runtime.worker import process_once
from tests.support.app import H, _login, _pod
from tests.support.execution import profile_raw
from tests.support.postgres import _run

pytestmark = pytest.mark.postgres
URL = "/api/skill-evolution/prompts/evolve_prompt/test"


def mixed_agent_session():
    refs = [{"source_session_key": "shared-root", "trace_id": trace,
             "revision": "fact-v1", "context_revision": "context-v1"} for trace in ("selected-trace", "other-trace")]
    return {
        "session_id": "shared-session", "source": "langfuse",
        "provenance": {"schema_version": "session-source.v1", "identity_verified": True,
                       "trace_identity_verified": True, "source_session_key": "shared-root",
                       "trace_revisions": refs, "target_trace_refs": copy.deepcopy(refs), "context_trace_refs": []},
        "turns": [
            {"source_trace_id": "selected-trace", "prompt_text": "Selected Agent task", "response_text": "Answer",
             "request_context": {"evidence_level": "generation_input", "messages": [
                 {"role": "system", "content": "Original business Prompt"},
                 {"role": "developer", "content": "Keep the shared business policy"}],
                 "execution_binding": {"evidence_level": "upstream_metadata",
                                       "execution_profile_id": "selected-agent", "agent_id": "agent-1"}}},
            {"source_trace_id": "other-trace", "prompt_text": "Other Agent task", "response_text": "Other answer",
             "request_context": {"evidence_level": "generation_input", "messages": [
                 {"role": "system", "content": "Other Agent Prompt"}],
                 "execution_binding": {"evidence_level": "upstream_metadata",
                                       "execution_profile_id": "other-agent", "agent_id": "agent-2"}}},
        ],
    }


def prepare_source(client, monkeypatch, session):
    raw = profile_raw("selected-agent", prefix="selected-")
    raw["affected_skill_ids"] = []
    response = client.post("/api/skill-evolution/execution-profiles", headers=H, json=raw)
    assert response.status_code == 201, response.text
    descriptor = {"session_id": session["session_id"], "content_ref": "immutable-source",
                  "content_hash": session_payload_hash(session)}

    async def archived(self, conn, *, session_id):
        return copy.deepcopy(descriptor) if session_id == session["session_id"] else None

    monkeypatch.setattr(SessionQueries, "get_session", archived)
    client.app.state.services.extras["session_payloads"] = SimpleNamespace(
        get_session=lambda ref: copy.deepcopy(session),
    )
    return descriptor


def test_stage_test_projects_selected_agent_targets_and_rejects_changed_archive(pg_env, tmp_path, monkeypatch):
    session = mixed_agent_session()
    before = copy.deepcopy(session)
    with _pod(pg_env, tmp_path, monkeypatch, pod="stage-source-scope") as client:
        _login(client, bootstrap=True)
        descriptor = prepare_source(client, monkeypatch, session)
        response = client.post(URL, headers=H, json={
            "session_id": session["session_id"], "execution_profile_id": "selected-agent",
        })
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        command = _run(pg_env, "default", lambda conn: EvolutionRepository(pg_env.tx).command(conn, job_id))
        frozen = command["payload"]["session"]
        assert [turn["source_trace_id"] for turn in frozen["_evidence_turns"]] == ["selected-trace"]
        assert [ref["trace_id"] for ref in frozen["provenance"]["target_trace_refs"]] == ["selected-trace"]
        assert [ref["trace_id"] for ref in frozen["provenance"]["context_trace_refs"]] == ["other-trace"]
        assert command["payload"]["evolution_context"]["execution_profile_id"] == "selected-agent"
        assert session == before
        descriptor["content_hash"] = "f" * 64
        mismatch = client.post(URL, headers=H, json={
            "session_id": session["session_id"], "execution_profile_id": "selected-agent",
        })
        assert mismatch.status_code == 409
        assert _run(pg_env, "default", lambda conn: conn.fetchval(
            f"SELECT count(*) FROM {pg_env.schema}.skill_commands",
        )) == 1


def test_queued_stage_worker_uses_accepted_model_and_settings_without_rereading_tenant_config(
    pg_env, tmp_path, monkeypatch,
):
    factories, calls = [], []

    class Model:
        def __init__(self, **kwargs):
            factories.append(copy.deepcopy(kwargs))

        async def chat(self, messages, **options):
            calls.append((copy.deepcopy(messages), copy.deepcopy(options)))
            return json.dumps({"type": "plan", "action_candidate": "skip", "rationale": "Inspect frozen input"})

    async def configure(conn, *, latest):
        configs = ConfigRepository(pg_env.tx)
        row = await configs.read_tenant_module(conn, "skills")
        value = {**row.config, "model": {"model": "latest-base" if latest else "accepted-base",
                                        "base_url": "https://model.example/v1"},
                 "prompt_overrides": {"evolve_prompt": "Latest instruction" if latest else "Accepted instruction"},
                 "stage_settings": {"evolve_prompt": {"temperature": 0.9 if latest else 0.15}}}
        await configs.write_tenant_module(conn, module="skills", expected_revision=row.revision, config=value)

    with _pod(pg_env, tmp_path, monkeypatch, pod="stage-model-scope") as client:
        _login(client, bootstrap=True)
        session = mixed_agent_session()
        prepare_source(client, monkeypatch, session)
        _run(pg_env, "default", lambda conn: configure(conn, latest=False))
        response = client.post(URL, headers=H, json={
            "session_id": session["session_id"], "execution_profile_id": "selected-agent",
        })
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        frozen = _run(pg_env, "default", lambda conn: EvolutionRepository(pg_env.tx).command(conn, job_id))
        assert frozen["payload"]["model"]["model"] == "accepted-base"
        _run(pg_env, "default", lambda conn: configure(conn, latest=True))
        original_read = ConfigRepository.read_tenant_module

        async def reject_live_skills_read(self, conn, module, **kwargs):
            if module == "skills":
                pytest.fail("an accepted stage test must use its frozen model configuration")
            return await original_read(self, conn, module, **kwargs)

        monkeypatch.setattr(ConfigRepository, "read_tenant_module", reject_live_skills_read)
        monkeypatch.setattr("team_skills.evolution.model.AsyncLLMClient", Model)
        worker = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers(),
                                extras=dict(client.app.state.services.extras))
        claimed = pg_env.tx.pool.run(process_once(worker, owner_id="stage-test-worker"))
        assert claimed.task_id == job_id
        completed = _run(pg_env, "default", lambda conn: EvolutionRepository(pg_env.tx).command(conn, job_id))
        assert json.loads(completed["result"]["output"])["action"] == "skip"
        assert factories[0]["model"] == "accepted-base"
        assert calls[0][0][0]["content"].startswith("Accepted instruction")
        assert calls[0][1]["temperature"] == 0.15
        assert completed["payload"] == frozen["payload"]
