"""Independent business-Agent evaluators, tenant isolation and frozen validation inputs."""
from __future__ import annotations

import copy

import pytest

from team_replay.config import ReplayConfig
from team_replay.evaluation import normalize_evaluation
from team_replay.evaluator_adapters import EvaluatorAdapterRepository
from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.config import BundleLimits
from team_skills.evolution.repository import EvolutionRepository
from team_skills.execution.evaluation import profile_evaluation
from team_skills.execution.evolution import attach_execution_proposal
from team_skills.execution.repository import ExecutionRepository
from team_skills.execution.reviewed_publication import require_current_environment
from tests.support.app import H, _login, _pod
from tests.support.execution import component_change, profile_raw, seed_reviewed_execution
from tests.support.postgres import _run

pytestmark = pytest.mark.postgres
URL = "/api/skill-evolution/execution-profiles"


def external(name):
    return {"mode": "external_agent", "external_agent": {
        "url": f"http://{name}.example/evaluate", "rubric": f"Evaluate {name}",
        "min_score": 50, "min_improvement": 1,
    }}


def register(client, profile_id):
    raw = profile_raw(profile_id, prefix=profile_id + "-")
    raw["affected_skill_ids"] = []
    response = client.post(URL, headers=H, json=raw)
    assert response.status_code == 201, response.text
    return response.json()


def set_evaluation(client, profile_id, value):
    path = URL + "/" + profile_id + "/evaluation"
    current = client.get(path, headers=H).json()
    response = client.put(path, headers=H, json={"expected_revision": current["revision"], "evaluation": value})
    assert response.status_code == 200, response.text
    return response.json()


def test_two_agents_have_independent_evaluators_and_can_explicitly_inherit(pg_env, tmp_path, monkeypatch):
    with _pod(pg_env, tmp_path, monkeypatch, pod="profile-evaluation") as client:
        _login(client, bootstrap=True)
        first, second = register(client, "agent-a"), register(client, "agent-b")
        inherited = client.get(URL + "/agent-a/evaluation", headers=H).json()
        assert inherited["source"] == "tenant_default"
        global_before = client.get("/api/replay-evaluation", headers=H).json()
        global_saved = client.put("/api/replay-evaluation", headers=H, json={
            "expected_revision": global_before["revision"], "evaluation": external("tenant"),
        }).json()
        assert client.get(URL + "/agent-a/evaluation", headers=H).json()["evaluation"] == global_saved["evaluation"]
        left = set_evaluation(client, "agent-a", external("first"))
        right = set_evaluation(client, "agent-b", external("second"))
        assert left["evaluation"] != right["evaluation"]
        assert left["source"] == right["source"] == "profile"
        assert client.get("/api/replay-evaluation", headers=H).json() == global_saved
        assert client.get(URL + "/agent-a/evaluation", headers=H).json() == left
        unchanged = client.get(URL + "/agent-a", headers=H).json()
        for key in ("environment", "execution_plan", "current_release_id", "composition_hash"):
            assert unchanged[key] == first[key]
        stale = client.put(URL + "/agent-a/evaluation", headers=H, json={
            "expected_revision": first["revision"], "evaluation": external("stale"),
        })
        assert stale.status_code == 409
        assert client.get(URL + "/agent-a/evaluation", headers=H).json() == left
        for method in (client.get, client.put):
            kwargs = {"json": {"expected_revision": left["revision"], "evaluation": external("foreign")}}
            isolated = method(URL + "/agent-a/evaluation", headers={"X-Tenant-Id": "alpha"},
                              **(kwargs if method == client.put else {}))
            assert isolated.status_code == 404
        explicit = set_evaluation(client, "agent-a", {"mode": "checklist_efficiency"})
        assert explicit["source"] == "profile" and explicit["evaluation"]["mode"] == "checklist_efficiency"
        restored = set_evaluation(client, "agent-a", None)
        assert restored["source"] == "tenant_default" and restored["evaluation"] == global_saved["evaluation"]
        assert client.get(URL + "/agent-b/evaluation", headers=H).json() == right
        assert second["current_release_id"] != first["current_release_id"]


@pytest.mark.parametrize("evaluation", [
    {"mode": "external_agent", "external_agent": {"api_key": "must-not-be-stored"}},
    {"mode": "external_agent", "external_agent": {"url": "http://user:password@host.example"}},
    {"mode": "external_agent", "external_agent": {"url": "http://judge.example", "secret_ref": "plaintext"}},
])
def test_invalid_agent_evaluator_preserves_revision_and_hides_credentials(
    pg_env, tmp_path, monkeypatch, evaluation,
):
    with _pod(pg_env, tmp_path, monkeypatch, pod="invalid-profile-evaluation") as client:
        _login(client, bootstrap=True)
        original = register(client, "agent")
        response = client.put(URL + "/agent/evaluation", headers=H, json={
            "expected_revision": original["revision"], "evaluation": evaluation,
        })
        assert response.status_code == 400
        assert "must-not-be-stored" not in response.text and "password@" not in response.text
        assert client.get(URL + "/agent/evaluation", headers=H).json()["revision"] == original["revision"]


def test_candidate_acceptance_freezes_the_selected_agent_evaluator(pg_env, tmp_path, monkeypatch):
    with _pod(pg_env, tmp_path, monkeypatch, pod="frozen-profile-evaluation") as client:
        _login(client, bootstrap=True)
        register(client, "candidate-agent")
        selected = set_evaluation(client, "candidate-agent", external("first"))

        async def create(conn):
            profile, release = await ExecutionRepository(pg_env.tx).current(conn, "candidate-agent")
            context = {"candidate_kind": "execution", "execution_profile_id": profile["profile_id"],
                       "base_release_id": release["release_id"],
                       "baseline_execution_plan": release["document"]["execution_plan"],
                       "affected_skill_ids": [], "skill_dependencies": []}
            detail = attach_execution_proposal(
                {"component_changes": [component_change(component_id="candidate-agent-main-prompt")]}, {},
                context=context, allowed_modules=["prompt"], working_bundle={}, skill_changed=False,
            )["_execution_detail"]
            detail["replay_cases"] = [{"case_id": "one", "query": "Reply to the customer", "skill_ids": [],
                                      "checks": [{"id": "R1", "kind": "output", "text": "Give a relevant answer"}]}]
            return await CandidateRepository(pg_env.tx).create(
                conn, tenant_id="default", skill_name=None, bundle={}, limits=BundleLimits(), detail=detail,
            )

        candidate = _run(pg_env, "default", create)
        path = f"/api/skill-candidates/{candidate['candidate_id']}/evaluate"
        headers = {**H, "Idempotency-Key": "freeze-profile-evaluator"}
        response = client.post(path, headers=headers)
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]

        def command():
            return _run(pg_env, "default", lambda conn: EvolutionRepository(pg_env.tx).command(conn, job_id))

        before = command()
        assert before["payload"]["replay_config"]["config"]["evaluation"] == selected["evaluation"]
        assert before["payload"]["detail"]["validation_plan"]["input_hash"]
        set_evaluation(client, "candidate-agent", external("changed"))
        retried = client.post(path, headers=headers)
        assert retried.status_code == 202 and retried.json()["job_id"] == job_id
        assert command() == before


def test_evaluator_adapter_selection_cannot_cross_tenants(pg_env, tmp_path, monkeypatch):
    source = ('EVALUATOR_ADAPTER = {"label": "Other tenant", "enabled": True}\n'
              'def evaluate(request, config, *, secret=""):\n'
              '    return {}\n')
    foreign = _run(pg_env, "beta", lambda conn: EvaluatorAdapterRepository(pg_env.tx).save(
        conn, tenant_id="beta", filename="foreign.py", source=source, expected_revision=None,
    ))
    with _pod(pg_env, tmp_path, monkeypatch, pod="foreign-profile-evaluator") as client:
        _login(client, bootstrap=True)
        original = register(client, "agent")
        value = external("foreign")
        value["external_agent"]["adapter"] = {key: foreign[key] for key in ("file", "revision", "source_hash")}
        response = client.put(URL + "/agent/evaluation", headers=H, json={
            "expected_revision": original["revision"], "evaluation": value,
        })
        assert response.status_code == 404
        assert client.get(URL + "/agent/evaluation", headers=H).json()["revision"] == original["revision"]


def test_publication_detects_own_evaluator_drift_without_conflicting_with_another_agent(pg_env):
    async def verify(conn):
        seeded = await seed_reviewed_execution(conn, pg_env.tx)
        before = copy.deepcopy(seeded["payload"])
        saved = {"payload": seeded["payload"]}
        await require_current_environment(conn, pg_env.tx, "default", saved)
        raw = profile_raw("another-agent", prefix="another-")
        raw["affected_skill_ids"] = []
        repo = ExecutionRepository(pg_env.tx)
        second, _ = await repo.register(conn, tenant_id="default", raw=raw, skill_dependencies=[], actor="test")
        await repo.set_evaluation(conn, "another-agent", expected_revision=second["revision"],
                                  evaluation=external("another"))
        await require_current_environment(conn, pg_env.tx, "default", saved)
        first = await repo.profile(conn, "instructor")
        await repo.set_evaluation(conn, "instructor", expected_revision=first["revision"],
                                  evaluation=external("changed"))
        with pytest.raises(CandidateStateError, match="validation configuration changed"):
            await require_current_environment(conn, pg_env.tx, "default", saved)
        assert seeded["payload"] == before

    _run(pg_env, "default", verify)


def test_effective_agent_evaluation_does_not_mutate_accepted_config():
    replay = ReplayConfig(7, {"evaluation": normalize_evaluation(external("tenant")), "concurrency": 2})
    before = copy.deepcopy(replay.config)
    first = profile_evaluation(replay, {"replay_evaluation": external("first")})
    second = profile_evaluation(replay, {"replay_evaluation": external("second")})
    assert first.config["evaluation"] != second.config["evaluation"]
    assert replay.config == before
    first.config["evaluation"]["external_agent"]["rubric"] = "Changed after selection"
    assert replay.config == before
