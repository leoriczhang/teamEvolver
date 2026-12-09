"""Real PostgreSQL acceptance tests for persisted Evolution and candidate review."""

from __future__ import annotations

import asyncio
import copy
import json
import os

import pytest

from session_ingestion.schemas import session_payload_hash
from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.config import BundleLimits
from team_skills.evolution.replay_case_synthesis import hydrate_cross_session_cases
from team_skills.evolution.repository import EvolutionRepository
from team_skills.evolution.schedule import evolution_tick
from team_skills.handlers import register_handlers
from team_skills.library.repository import SkillLibraryRepository
from teamEvolver.config_runtime import ConfigRepository
from teamEvolver.runtime.services import build_services
from teamEvolver.runtime.worker import process_once
from tests.support.app import H, _login, _pod
from tests.support.candidates import candidate, seed_candidate
from tests.support.postgres import _run
from tests.support.skills import _skill_md

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEAMEVOLVER_TEST_PG_DSN"),
    reason="TEAMEVOLVER_TEST_PG_DSN is not configured",
)


def command(env, command_id):
    return _run(env, "default", lambda conn: EvolutionRepository(env.tx).command(conn, command_id))


def enable_auto_evaluate(client):
    url = "/api/skill-evolution/settings"
    settings = client.get(url, headers=H).json()
    saved = client.put(url, headers=H, json={"revision": settings["revision"],
                                          "validation": {"auto_evaluate": True}})
    assert saved.status_code == 200, saved.text


async def accept_replay(job, config):
    return {"verdict": "accept", "accepted": True, "runtime_gate": {"status": "passed"}}


async def synthesize_replay_cases(**kwargs):
    source_ids = [session["session_id"] for session in kwargs["sessions"]]
    cases = [{
        "case_id": f"cross-session-{index + 1}",
        "query": f"Representative task {index + 1}",
        "skill_ids": [kwargs["skill_name"]],
        "checks": [
            {"id": f"R{number + 1:02d}", "kind": "output", "text": f"Condition {number + 1}"}
            for number in range(7)
        ],
        "materials": [],
        "provenance": {"session_ids": source_ids},
        "replay": {"progressive_disclosure": {"batch_size": 2}},
        "metadata": {},
    } for index in range(2)]
    return hydrate_cross_session_cases(cases, kwargs["sessions"], skill_name=kwargs["skill_name"])


def worker(env, **extras):
    return build_services(
        role="worker",
        tx=env.tx,
        handlers=register_handlers(),
        extras={
            "skill_replay": accept_replay,
            "replay_case_synthesizer": synthesize_replay_cases,
            **extras,
        },
    )


def drive(env, services, **options):
    return env.tx.pool.run(process_once(services, owner_id="worker-a", **options))


@pytest.mark.postgres
def test_saved_thresholds_refresh_prompt_preview_and_pin_new_cycles(pg_env, tmp_path, monkeypatch):
    path = "/api/skill-evolution/settings"
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        revision = client.get(path, headers=H).json()["revision"]
        runs = []
        for minimum in (1, 3):
            changed = client.put(path, headers=H, json={
                "revision": revision, "evolve": {"min_group_sessions": minimum, "min_group_users": minimum},
            })
            assert changed.status_code == 200, changed.text
            revision = changed.json()["revision"]
            assert client.get(path, headers=H).json()["evolve"]["min_group_users"] == minimum
            detail = client.get("/api/skill-evolution/prompts/evolve_skill", headers=H).json()
            assert f"最少独立会话数：{minimum}" in detail["expanded_prompt"]
            assert f"最少不同用户数：{minimum}" in detail["expanded_prompt"]
            accepted = client.post("/api/skill-evolution/trigger", headers=H, json={})
            assert accepted.status_code == 202, accepted.text
            runs.append(accepted.json()["job_id"])
        for run, minimum in zip(runs, (1, 3), strict=True):
            frozen = command(pg_env, run)["payload"]["config"]
            assert frozen["min_group_sessions"] == frozen["min_group_users"] == minimum


@pytest.mark.postgres
def test_candidate_routes_are_shared_audited_and_rejection_is_terminal(pg_env, tmp_path, monkeypatch):
    cid = seed_candidate(pg_env)
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as a, _pod(pg_env, tmp_path, monkeypatch, pod="b") as b:
        _login(a, bootstrap=True)
        _login(b, bootstrap=False)
        url = f"/api/skill-candidates/{cid}"
        marked = a.patch(url + "/feedback", headers=H, json={"reviewed": True})
        assert marked.status_code == 200, marked.text
        assert b.get(url + "/detail", headers=H).json()["feedback"]["reviewed"]
        assert a.patch(url + "/feedback", headers=H, json={"adopted": True}).status_code == 400
        assert b.post(url + "/reject", headers=H).json()["feedback"]["rejected"]
        assert a.put(url + "/content", headers=H, json={"content": "late"}).status_code == 409
        events = _run(pg_env, "default", lambda c: CandidateRepository(pg_env.tx).events(c, cid))
        assert [e["kind"] for e in events] == ["created", "feedback", "transition"]
        assert a.get("/api/skill-candidates?scope=invalid", headers=H).status_code == 400


@pytest.mark.postgres
def test_acceptance_survives_api_restart_and_idempotent_submit(pg_env, tmp_path, monkeypatch):
    cid = seed_candidate(pg_env)
    seen = []

    async def replay(job, config):
        seen.append(config.get("min_group_users"))
        return await accept_replay(job, config)

    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as a:
        _login(a, bootstrap=True)
        headers = {**H, "Idempotency-Key": "evaluate-once"}
        url = f"/api/skill-candidates/{cid}/evaluate"
        response = a.post(url, headers=headers)
        assert response.status_code == 202, response.text
        jid = response.json()["job_id"]
        assert not seen
    with _pod(pg_env, tmp_path, monkeypatch, pod="b") as b:
        _login(b, bootstrap=False)
        assert b.post(url, headers=headers).json()["job_id"] == jid
        # The accepted task pins the full effective config.
        async def change_config(conn):
            await conn.execute(
                f"UPDATE {pg_env.schema}.tenant_configs SET config=jsonb_set(config,'{{min_group_users}}','99') "
                "WHERE module='skills'",
            )

        _run(pg_env, "default", change_config)
        drive(pg_env, worker(pg_env, skill_replay=replay))
        assert seen == [2]
        assert b.get(response.json()["status_url"], headers=H).json()["status"] == "succeeded"
        assert candidate(pg_env, cid)["verdict"] == "accept"
        assert command(pg_env, jid)["result"]["status"] == "evaluated"


@pytest.mark.postgres
def test_edit_while_replay_runs_discards_stale_verdict(pg_env, tmp_path, monkeypatch):
    cid = seed_candidate(pg_env)

    async def replay(job, config):
        async with pg_env.tx.tenant_tx("default") as conn:
            await CandidateRepository(pg_env.tx).revise_content(
                conn,
                tenant_id="default",
                candidate_id=cid,
                bundle={"SKILL.md": _skill_md("demo", "new")},
                limits=BundleLimits(),
                actor="human",
                expected_revision=1,
            )
        return await accept_replay(job, config)

    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        r = client.post(f"/api/skill-candidates/{cid}/validate", headers=H, json={"mode": "auto"})
        drive(pg_env, worker(pg_env, skill_replay=replay))
    row = candidate(pg_env, cid)
    assert (row["revision"], row["status"], row["verdict"]) == (2, "open", "")
    assert command(pg_env, r.json()["job_id"])["result"]["status"] == "stale"


@pytest.mark.postgres
def test_automatic_evolution_cannot_overwrite_a_validating_candidate(pg_env):
    cid = seed_candidate(pg_env)

    async def verify(conn):
        repo = CandidateRepository(pg_env.tx)
        await repo.transition(conn, tenant_id="default", candidate_id=cid, to_status="validating",
                              actor="human", expected_revision=1, validate_task_id="fixed-replay")
        with pytest.raises(CandidateStateError, match="validating"):
            await repo.create(conn, tenant_id="default", skill_name="demo",
                              bundle={"SKILL.md": _skill_md("demo", "automatic update")},
                              limits=BundleLimits(), actor="evolution")
        value = await repo.require(conn, cid)
        assert value["revision"] == 1 and value["status"] == "validating"
        assert value["validate_task_id"] == "fixed-replay"

    _run(pg_env, "default", verify)


@pytest.mark.postgres
def test_publish_and_version_provenance_are_atomic(pg_env, tmp_path, monkeypatch):
    cid = seed_candidate(pg_env)
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        r = client.post(f"/api/skill-candidates/{cid}/validate", headers=H, json={"mode": "auto"})
        assert r.status_code == 202
        drive(pg_env, worker(pg_env))
        row = candidate(pg_env, cid)
        assert row["status"] == "published" and row["adopted"] and not row["reviewed"]
        assert command(pg_env, r.json()["job_id"])["result"]["version"] == 1
        provenance = client.get("/api/skills/demo/versions/1", headers=H).json()["evolution"]
        assert provenance["job_id"] == cid and provenance["candidate_revision"] == 1


@pytest.mark.postgres
def test_runtime_failure_blocks_automatic_publication(pg_env, tmp_path, monkeypatch):
    cid = seed_candidate(pg_env)

    async def replay(job, config):
        return {"verdict": "accept", "runtime_gate": {"status": "inconclusive"}}

    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        r = client.post(f"/api/skill-candidates/{cid}/validate", headers=H, json={"mode": "auto"})
        drive(pg_env, worker(pg_env, skill_replay=replay))
    assert candidate(pg_env, cid)["status"] == "open"
    assert command(pg_env, r.json()["job_id"])["result"]["status"] == "inconclusive"


@pytest.mark.postgres
def test_publish_transaction_failure_does_not_claim_published(pg_env, tmp_path, monkeypatch):
    cid = seed_candidate(pg_env)
    original = SkillLibraryRepository.commit_bundle

    async def fail_after_version(self, *args, **kwargs):
        await original(self, *args, **kwargs)
        raise RuntimeError("injected commit failure")

    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        response = client.post(f"/api/skill-candidates/{cid}/validate", headers=H, json={"mode": "auto"})
        monkeypatch.setattr(SkillLibraryRepository, "commit_bundle", fail_after_version)
        drive(pg_env, worker(pg_env))
        row = candidate(pg_env, cid)
        assert row["status"] == "validating" and not row["adopted"]
        assert command(pg_env, response.json()["job_id"])["result"] is None
        assert client.get("/api/skills", headers=H).json()["skills"] == []
        monkeypatch.setattr(SkillLibraryRepository, "commit_bundle", original)
        _run(
            pg_env,
            "default",
            lambda conn: conn.execute(
                f"UPDATE {pg_env.schema}.worker_tasks SET available_at=now() WHERE status='retry_wait'",
            ),
        )
        drive(pg_env, worker(pg_env))
        assert candidate(pg_env, cid)["published_version"] == 1


class Payloads:
    def __init__(self):
        self.data = {}

    def get_session(self, ref):
        return copy.deepcopy(self.data[ref])


def seed_session(env, payloads, sid, user, skill="", runtime=None):
    session = {
        "session_id": sid,
        "_summary": "A reusable lesson.",
        "turns": [
            {
                "turn_num": 1,
                "prompt_text": "Do this",
                "response_text": "Done",
                "read_skills": [skill] if skill else [],
            }
        ],
        "_judge_scores": {
            "source": "llm",
            **{
                k: 0.8
                for k in (
                    "overall_score",
                    "task_completion",
                    "response_quality",
                    "efficiency",
                    "tool_usage",
                )
            },
        },
        "value_judge": {"mode": "merged", "decision": "valuable", "confidence": 0.9, "reason": "Reusable"},
    }
    if runtime:
        session["runtime"] = copy.deepcopy(runtime)
    payloads.data[sid] = session

    async def seed(conn):
        await conn.execute(
            f"INSERT INTO {env.schema}.sessions "
            "(tenant_id,session_id,user_id,decision,content_ref,content_hash) "
            "VALUES ('default',$1,$2,'valuable',$1,$3)",
            sid,
            user,
            session_payload_hash(session),
        )

    _run(env, "default", seed)


@pytest.mark.postgres
def test_selected_session_experience_stages_without_an_existing_entry(pg_env, tmp_path, monkeypatch):
    from team_skills.evolution.experience import workflow

    payloads = Payloads()
    library = SkillLibraryRepository(pg_env.tx)
    doc = _skill_md("video-demo")

    def commit(data, mutation, **kwargs):
        return _run(pg_env, "default", lambda conn: library.commit_bundle(
            conn, tenant_id="default", name="video-demo", bundle={"SKILL.md": data}, mutation_id=mutation,
            limits=BundleLimits(), **kwargs,
        ))

    commit(doc, "manual-test-v1")
    doc += b"\nUse a preview cut for timing.\n"
    commit(doc, "manual-test-v2", base_version=1, source="operator-release", metadata={
        "operator_replay_skipped": True, "operator_decision": "Publish test baseline v2",
    })
    head = _run(pg_env, "default", lambda conn: library.get_skill(conn, "video-demo"))
    assert head["version"] == 2

    def archive_session(sid, user):
        seed_session(pg_env, payloads, sid, user, "video-demo")
        archive = payloads.data[sid]
        archive.pop("_summary")
        archive["turns"].extend([
            {"turn_num": 2, "prompt_text": "Hold the title until the handoff.", "response_text": "Adjusted timing."},
            {"turn_num": 3, "prompt_text": "Match the cut to the downbeat.", "response_text": "Aligned the cut."},
        ])
        meta = {"title": "Historical preview", "skill_versions_revision": 1,
                "used_skill_versions": [{"name": "video-demo", "skill_id": head["skill_id"], "version": 1}]}
        _run(pg_env, "default", lambda conn: conn.execute(
            f"UPDATE {pg_env.schema}.sessions SET decision='skipped', content_hash=$1, meta=$2::jsonb, "
            "business_time='2026-11-27 09:00+08' WHERE session_id=$3",
            session_payload_hash(archive), json.dumps(meta), sid,
        ))
        return archive

    archive = archive_session("picked", "alice")
    calls = []

    class Model:
        async def chat(self, messages, **kwargs):
            inputs = json.loads(messages[1]["content"])
            turns = inputs["turns"]
            assert len(turns) == 3
            assert "Use a preview cut" in inputs["skill_md"]
            calls.append(turns)
            return json.dumps({"notes": [{
                "title": "Preview first", "when": "Motion iteration", "procedure": "Try a preview cut",
                "check": "Compare key frames", "signal_ids": [turns[0]["id"]],
            }]})

    async def model(*args):
        return Model()

    monkeypatch.setattr(workflow, "model_for", model)
    services = worker(pg_env, session_payloads=payloads)
    endpoint = "/api/skill-evolution/experience"
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        request = {"session_ids": ["picked"], "target_skill": "video-demo"}
        assert client.post(endpoint, headers=H, json={**request, "connection_id": "wrong-ma"}).status_code == 400
        receipt = client.post(endpoint, headers={**H, "Idempotency-Key": "manual-test"}, json=request)
        assert receipt.status_code == 202, receipt.text
        job = receipt.json()["job_id"]
        replayed = client.post(endpoint, headers={**H, "Idempotency-Key": "manual-test"}, json=request)
        assert replayed.json()["job_id"] == job
        assert not calls
        assert command(pg_env, job)["payload"]["operation"] == "historical"
        drive(pg_env, services, kinds=("skill.experience",))
        result = client.get(f"/api/skill-evolution/jobs/{job}/result", headers=H).json()["result"]
        assert result["status"] == "candidate_created"
        assert result["notes"][0]["sources"] == [{"session_id": "picked", "turn": 1}]
        assert client.get(endpoint, headers=H).json()["jobs"][0]["outcome"] == "candidate_created"
        assert client.get("/api/skill-candidates", headers=H).json()["total"] == 1 and len(calls) == 1
        cid = result["candidate_id"]
        repo = CandidateRepository(pg_env.tx)
        assert candidate(pg_env, cid)["status"] == "open"
        bundle = _run(pg_env, "default", lambda conn: repo.read_bundle(conn, cid))
        assert b"references/experience/" in bundle["SKILL.md"]
        assert bundle[result["notes"][0]["path"]] == result["notes"][0]["markdown"].encode()
        assert _run(pg_env, "default", lambda conn: library.read_current_bundle(conn, "video-demo"))[1] == {
            "SKILL.md": doc,
        }
        assert not _run(pg_env, "default", lambda conn: EvolutionRepository(pg_env.tx).consumed(conn, [
            {"session_id": "picked", "content_hash": session_payload_hash(archive)},
        ]))
        archive_session("followup", "bob")
        retry = client.post(endpoint, headers=H, json={**request, "session_ids": ["followup"]})
        assert retry.status_code == 202, retry.text
        drive(pg_env, services, kinds=("skill.experience",))
        new_job = retry.json()["job_id"]
        merged = client.get(f"/api/skill-evolution/jobs/{new_job}/result", headers=H).json()["result"]
        assert merged["status"] in {"already_staged", "merged_into_candidate"}
        path = result["notes"][0]["path"]
        final = _run(pg_env, "default", lambda conn: repo.read_bundle(conn, cid))
        assert final[path].decode().count("# Preview first") == 1
        assert b"Compare key frames" in final[path]
        batch = candidate(pg_env, cid)["detail"]["experience_batch"]
        sources = batch["sources"]
        assert {s["session_id"] for n in sources if n["path"] == path for s in n["sources"]} == {
            "picked", "followup",
        }
        drafts_response = client.get("/api/skill-evolution/experience/drafts", headers=H).json()
        drafts = {d["title"]: d for d in drafts_response["drafts"]}
        assert drafts["Preview first"]["status"] == "candidate"
        assert drafts["Preview first"]["path"] == path
        assert _run(pg_env, "default", lambda conn: library.get_skill(conn, "video-demo"))["version"] == 2


@pytest.mark.postgres
@pytest.mark.parametrize("runtime_change", [None, "model", "environment"])
def test_evolution_worker_creates_candidate_and_consumes_once(pg_env, tmp_path, monkeypatch, runtime_change):
    from team_replay.fingerprints import execution_fingerprint

    runtime = {
        "type": "managed-agents", "connection_id": "ma",
        "agent_graph": {"agents": {"agent": {"id": "agent", "version": 7,
                                           "model": {"id": "source-model"}, "skills": []}}},
        "environment": {"id": "source-env", "name": "source", "config": {"setup_script": "source setup"}},
    } if runtime_change else None
    current_runtime = copy.deepcopy(runtime)
    if runtime_change == "model":
        current_runtime["agent_graph"]["agents"]["agent"]["model"]["id"] = "current-model"
    elif runtime_change == "environment":
        current_runtime["environment"]["config"]["setup_script"] = "current setup"
    async def fingerprints(tenant, *, conn=None):
        return {"ma": execution_fingerprint(current_runtime)} if current_runtime else {}

    payloads = Payloads()
    seed_session(pg_env, payloads, "s1", "alice", runtime=runtime)
    seed_session(pg_env, payloads, "s2", "bob", runtime=runtime)
    calls = []

    async def planner(**kwargs):
        calls.append(kwargs["name"])
        return {
            "action": "create_skill",
            "skill": {
                "name": "demo",
                "description": "Use for testing",
                "content": "Steps",
            },
            "rationale": "shared lesson",
        }

    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        enable_auto_evaluate(client)
        first = client.post("/api/skill-evolution/trigger", headers=H, json={})
        assert first.status_code == 202, first.text
        services = worker(pg_env, skill_planner=planner, session_payloads=payloads,
                          ma_automatic_fingerprints=fingerprints)
        drive(pg_env, services, kinds=["skill.evolve"])
        result = command(pg_env, first.json()["job_id"])["result"]
        assert result["sessions"] == 2 and result["candidates_queued"] == 1
        rows = client.get("/api/skill-candidates", headers=H).json()["candidates"]
        assert len(rows) == 1 and rows[0]["review_status"] == "validating"
        item = candidate(pg_env, rows[0]["job_id"])
        if runtime:
            sources = item["detail"]["execution_provenance"]
            assert {s["session_id"] for s in sources} == {"s1", "s2"}
            assert all(s["agents"][0]["model"]["id"] == "source-model" for s in sources)
            assert all(s["environment"]["id"] == "source-env" for s in sources)
            detail = client.get(f"/api/skill-candidates/{item['candidate_id']}/detail", headers=H).json()
            assert detail["execution_provenance"] == sources
            assert result["evolutions"][0]["execution_provenance"] == sources
        assert len(item["detail"]["replay_cases"]) == 2
        assert all(
            len(case["provenance"]["session_ids"]) >= 2
            and len(case["checks"]) == 7
            and case["provenance"]["synthesis_mode"] == "cross_session"
            for case in item["detail"]["replay_cases"]
        )
        drive(pg_env, services, kinds=["skill.validate"])
        client.post("/api/skill-evolution/trigger", headers=H, json={})
        drive(pg_env, services, kinds=["skill.evolve"])
        assert len(calls) == 1
        assert client.get("/history?session_id=s1", headers=H).json()["cycles"][0]["result"]["sessions"] == 2


@pytest.mark.postgres
def test_missing_execution_snapshot_does_not_prevent_queued_review(pg_env, tmp_path, monkeypatch):
    payloads = Payloads()
    seed_session(pg_env, payloads, "s1", "alice")
    seed_session(pg_env, payloads, "s2", "bob")
    calls = []

    async def planner(**kwargs):
        calls.append(kwargs["name"])
        return {
            "action": "create_skill",
            "skill": {"name": "demo", "description": "Use for testing", "content": "Steps"},
            "rationale": "shared lesson",
        }

    async def missing_snapshot(*args, **kwargs):
        raise ValueError("Recorded MA configuration or input materials are incomplete")

    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        enable_auto_evaluate(client)
        response = client.post("/api/skill-evolution/trigger", headers=H, json={})
        services = worker(pg_env, skill_planner=planner, session_payloads=payloads,
                          ma_freeze_replay=missing_snapshot)
        drive(pg_env, services, kinds=["skill.evolve"])
        result = command(pg_env, response.json()["job_id"])["result"]
        rows = client.get("/api/skill-candidates", headers=H).json()["candidates"]
        assert result["candidates_queued"] == 1
        item = candidate(pg_env, rows[0]["job_id"])
        assert item["status"] == "validating" and not item["verdict"] and item["validate_task_id"]
        assert not item["evaluation"]
        assert len(item["detail"]["replay_cases"]) == 2
        events = _run(pg_env, "default", lambda conn: CandidateRepository(pg_env.tx).events(conn, item["candidate_id"]))
        assert [event["kind"] for event in events] == ["created", "transition"]
        accepted = command(pg_env, f"evaluate:{item['candidate_id']}:r1")
        assert accepted["payload"]["ma_errors"]
        assert all("incomplete" in reason for reason in accepted["payload"]["ma_errors"].values())
        assert len(calls) == 1


@pytest.mark.postgres
def test_automatic_evolution_and_publish_policies(pg_env, tmp_path, monkeypatch):
    payloads = Payloads()
    seed_session(pg_env, payloads, "auto-s1", "alice")
    seed_session(pg_env, payloads, "auto-s2", "bob")

    async def planner(**kwargs):
        return {
            "action": "create_skill",
            "skill": {"name": "automatic-demo", "description": "Automatic policy", "content": "Steps"},
        }

    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        settings = client.get("/api/skill-evolution/settings", headers=H).json()
        saved = client.put(
            "/api/skill-evolution/settings",
            headers=H,
            json={
                "revision": settings["revision"],
                "evolve": {
                    **settings["evolve"],
                    "evolution_trigger_mode": "automatic",
                    "evolution_interval_seconds": 60,
                },
                "validation": {"auto_evaluate": True, "publish_mode": "automatic"},
            },
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["validation"]["publish_mode"] == "automatic"
        services = worker(pg_env, skill_planner=planner, session_payloads=payloads)
        services.extras["config_repo"] = ConfigRepository(pg_env.tx)
        dispatched = pg_env.tx.pool.run(evolution_tick(services, tenant_id="default"))
        assert dispatched["state"] == "enqueued"
        assert pg_env.tx.pool.run(evolution_tick(services, tenant_id="default"))["state"] == "active"
        drive(pg_env, services, kinds=["skill.evolve"])
        evolution = command(pg_env, dispatched["job_id"])
        assert evolution["result"] and evolution["result"]["candidates_queued"] == 1, evolution
        drive(pg_env, services, kinds=["skill.validate"])
        rows = client.get("/api/skill-candidates?scope=all", headers=H).json()["candidates"]
        assert rows[0]["review_status"] == "published"


@pytest.mark.postgres
def test_missing_analysis_fails_before_candidate_is_created(pg_env, tmp_path, monkeypatch):
    payloads = Payloads()
    seed_session(pg_env, payloads, "s1", "alice")
    payloads.data["s1"].pop("_summary")
    _run(
        pg_env,
        "default",
        lambda conn: conn.execute(
            f"UPDATE {pg_env.schema}.sessions SET content_hash=$1 WHERE session_id='s1'",
            session_payload_hash(payloads.data["s1"]),
        ),
    )
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        client.post("/api/skill-evolution/trigger", headers=H, json={})
        drive(pg_env, worker(pg_env, skill_planner=lambda **kw: None, session_payloads=payloads))
        assert client.get("/api/skill-candidates", headers=H).json()["total"] == 0


@pytest.mark.postgres
def test_retry_resumes_completed_branches_without_revising_them(pg_env, tmp_path, monkeypatch):
    payloads = Payloads()
    for number, skill in enumerate(("first", "first", "second", "second")):
        seed_session(pg_env, payloads, f"s{number}", f"user{number}", skill)
    calls = []

    async def planner(**kwargs):
        name = kwargs["name"]
        calls.append(name)
        if name == "second" and calls.count(name) == 1:
            raise RuntimeError("temporary model failure")
        return {
            "action": "create_skill",
            "skill": {
                "name": name,
                "description": "Use when testing",
                "content": "Steps",
            },
        }

    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        response = client.post("/api/skill-evolution/trigger", headers=H, json={})
        services = worker(pg_env, skill_planner=planner, session_payloads=payloads)
        drive(pg_env, services, kinds=["skill.evolve"])
        assert command(pg_env, response.json()["job_id"])["result"] is None
        # Branches prepare concurrently; their first-attempt order is not a contract.
        assert sorted(calls) == ["first", "second"]
        _run(
            pg_env,
            "default",
            lambda conn: conn.execute(
                f"UPDATE {pg_env.schema}.worker_tasks SET available_at=now() WHERE status='retry_wait'",
            ),
        )
        drive(pg_env, services, kinds=["skill.evolve"])
        rows = client.get("/api/skill-candidates", headers=H).json()["candidates"]
    assert calls[2:] == ["second"]
    assert sorted((r["skill_name"], r["candidate_revision"]) for r in rows) == [("first", 1), ("second", 1)]
    assert command(pg_env, response.json()["job_id"])["result"]["sessions"] == 4


@pytest.mark.postgres
def test_worker_renews_long_attempt_and_second_pod_cannot_claim(pg_env):
    async def setup(conn):
        await worker(pg_env).tasks.enqueue(conn, tenant_id="default", task_id="long", kind="skill.validate")

    _run(pg_env, "default", setup)
    observed = []
    renewed, finish = asyncio.Event(), asyncio.Event()
    heartbeats = 0

    async def long_handler(task, services):
        await finish.wait()
        async with services.tx.tenant_tx("default") as conn:
            await services.tasks.require_current(conn, task)
        from teamEvolver.runtime import HandlerResult

        return HandlerResult.succeed()

    services = build_services(role="worker", tx=pg_env.tx, handlers={"skill.validate": long_handler})
    original_heartbeat = services.tasks.heartbeat

    async def observe_heartbeat(*args, **kwargs):
        nonlocal heartbeats
        alive = await original_heartbeat(*args, **kwargs)
        if alive:
            heartbeats += 1
            if heartbeats >= 4:
                renewed.set()
        return alive

    services.tasks.heartbeat = observe_heartbeat

    async def run():
        # Observe real committed renewals beyond the original lease. A 60 ms
        # lease races connection/transaction latency on a remote PostgreSQL.
        running = asyncio.create_task(process_once(services, owner_id="a", lease_seconds=1.5))
        try:
            await asyncio.wait_for(renewed.wait(), timeout=10)
            observed.append(await process_once(services, owner_id="b", lease_seconds=1.5))
        finally:
            finish.set()
            await running

    pg_env.tx.pool.run(run())
    assert observed == [None]
    assert _run(pg_env, "default", lambda c: services.tasks.get(c, task_id="long"))["status"] == "succeeded"


@pytest.mark.postgres
def test_new_evolution_tables_are_tenant_isolated(pg_env, tmp_path, monkeypatch):
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        response = client.post("/api/skill-evolution/trigger", headers=H, json={})
    assert (
        _run(
            pg_env,
            "alpha",
            lambda c: EvolutionRepository(pg_env.tx).command(
                c,
                response.json()["job_id"],
            ),
        )
        is None
    )


@pytest.mark.postgres
def test_superseded_attempt_stops_before_new_side_effect(pg_env):
    effects = []
    ready = asyncio.Event()

    async def handler(task, services):
        ready.set()
        await asyncio.sleep(0.3)
        effects.append("late write")
        from teamEvolver.runtime import HandlerResult

        return HandlerResult.succeed()

    services = build_services(role="worker", tx=pg_env.tx, handlers={"skill.validate": handler})
    _run(
        pg_env,
        "default",
        lambda conn: services.tasks.enqueue(
            conn,
            tenant_id="default",
            task_id="superseded",
            kind="skill.validate",
        ),
    )

    async def run():
        attempt = asyncio.create_task(process_once(services, owner_id="old", lease_seconds=0.09))
        await ready.wait()
        async with pg_env.tx.tenant_tx("default") as conn:
            await conn.execute(
                f"UPDATE {pg_env.schema}.worker_tasks SET fence=fence+1,owner_id='new' WHERE task_id='superseded'",
            )
        await attempt

    pg_env.tx.pool.run(run())
    assert effects == []
    row = _run(pg_env, "default", lambda conn: services.tasks.get(conn, task_id="superseded"))
    assert row["owner_id"] == "new" and row["status"] == "running"
