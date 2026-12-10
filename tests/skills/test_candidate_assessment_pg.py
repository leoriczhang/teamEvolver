"""Review publication and completion reuse through real fenced PG Worker tasks."""
import base64
import copy
import json
import os
from types import SimpleNamespace

import pytest

from team_replay.contracts import skill_job_from_spec
from team_replay.repository import ReplayRepository
from team_replay.runner import evaluate_spec
from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.config import BundleLimits, load_skills_config
from team_skills.evolution.candidate_pipeline import submit_validation
from team_skills.evolution.repository import EvolutionRepository
from team_skills.handlers import register_handlers
from team_skills.library.repository import SkillLibraryRepository
from teamEvolver.config_runtime import ConfigRepository
from teamEvolver.runtime.services import build_services
from teamEvolver.runtime.worker import process_once
from tests.support.app import H, _login, _pod
from tests.support.candidates import candidate, seed_candidate
from tests.support.postgres import _run
from tests.support.replay import Host, judge, spec
from tests.support.skills import _skill_md

pytestmark = [pytest.mark.postgres, pytest.mark.skipif(
    not os.environ.get("TEAMEVOLVER_TEST_PG_DSN"), reason="isolated PostgreSQL required",
)]


def test_assessment_timeout_is_validated_tenant_scoped_and_frozen_at_acceptance(pg_env, tmp_path, monkeypatch):
    cid = seed_candidate(pg_env)
    configs = ConfigRepository(pg_env.tx)
    with _pod(pg_env, tmp_path, monkeypatch, pod="timeout") as client:
        _login(client, bootstrap=True)
        url = "/api/skill-evolution/settings"
        original = client.get(url, headers=H).json()
        assert original["validation"]["assessment_timeout_seconds"] is None
        for invalid in (0, -1, True, 600.5, "600"):
            result = client.put(url, headers=H, json={
                "revision": original["revision"], "validation": {"assessment_timeout_seconds": invalid},
            })
            assert result.status_code == 400, result.text
        changed = client.put(url, headers=H, json={
            "revision": original["revision"], "validation": {"assessment_timeout_seconds": 900},
        })
        assert changed.status_code == 200, changed.text
        assert changed.json()["validation"]["assessment_timeout_seconds"] == 900
        assert client.put(url, headers=H, json={
            "revision": original["revision"], "validation": {"assessment_timeout_seconds": 60},
        }).status_code == 409
        headers = {**H, "Idempotency-Key": "fixed-review-timeout"}
        accepted = client.post(f"/api/skill-candidates/{cid}/evaluate", headers=headers)
        assert accepted.status_code == 202, accepted.text
        cleared = client.put(url, headers=H, json={
            "revision": changed.json()["revision"], "validation": {"assessment_timeout_seconds": None},
        })
        assert cleared.status_code == 200 and cleared.json()["validation"]["assessment_timeout_seconds"] is None
        assert client.post(f"/api/skill-candidates/{cid}/evaluate", headers=headers).json() == accepted.json()
        other = _run(pg_env, "alpha", lambda c: load_skills_config(configs, c))
        assert other.get("assessment_timeout_seconds") is None
        command = _run(pg_env, "default", lambda c: EvolutionRepository(pg_env.tx).command(
            c, accepted.json()["job_id"],
        ))
        assert command["payload"]["config"]["assessment_timeout_seconds"] == 900
        assert command["result"] is None


def test_legacy_review_cannot_publish_without_replay(pg_env, tmp_path, monkeypatch):
    cid = seed_candidate(pg_env)
    repo = CandidateRepository(pg_env.tx)
    review = {"recommended_publish": True, "replay": {"validation_method": "experience_review",
              "verdict": "accept", "assessment": {"source": "model", "verdict": "accept", "evidence_refs": ["s"]}}}
    _run(pg_env, "default", lambda conn: repo.record_verdict(
        conn, tenant_id="default", candidate_id=cid, revision=1, verdict="accept", evaluation=review,
    ))
    methods = []

    async def evaluate(job, config):
        methods.append(job.get("validation_method"))
        return {"verdict": "inconclusive", "validation_method": "full_ab", "reason": "No eligible replay case"}

    services = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers(),
                              extras={"config_repo": ConfigRepository(pg_env.tx), "skill_replay": evaluate})
    with _pod(pg_env, tmp_path, monkeypatch, pod="replay-required") as client:
        _login(client, bootstrap=True)
        url = f"/api/skill-candidates/{cid}"
        response = client.post(url + "/evaluate", headers=H, json={"validation_method": "experience_review"})
        assert response.status_code == 400
        accepted = client.post(url + "/validate", headers=H, json={"mode": "auto"})
        assert accepted.status_code == 202, accepted.text
        saved = _run(pg_env, "default", lambda c: EvolutionRepository(pg_env.tx).command(c, accepted.json()["job_id"]))
        assert saved["payload"]["validation_method"] == "full_ab"
        pg_env.tx.pool.run(process_once(services, owner_id="replay-required", kinds=["skill.validate"]))
    row = candidate(pg_env, cid)
    assert len(methods) == 1
    assert row["status"] == "open" and not row["published_version"]
    assert row["evaluation"]["recommended_publish"] is False


@pytest.mark.parametrize("mode", ["force", "confirm"])
def test_admin_can_confirm_current_revision_without_overwriting_replay_result(pg_env, tmp_path, monkeypatch, mode):
    cid = seed_candidate(pg_env)
    repo = CandidateRepository(pg_env.tx)
    evaluation = {"recommended_publish": False, "replay": {"verdict": "inconclusive"}}
    _run(pg_env, "default", lambda conn: repo.record_verdict(
        conn, tenant_id="default", candidate_id=cid, revision=1, verdict="inconclusive", evaluation=evaluation,
    ))

    with _pod(pg_env, tmp_path, monkeypatch, pod="force-publication") as client:
        _login(client, bootstrap=True)
        url = f"/api/skill-candidates/{cid}/validate"
        reason = "The judge missed the delivered subtitle."
        response = client.post(url, headers=H, json={
            "mode": mode, "candidate_revision": 1, "confirmation_reason": reason,
        })
        assert response.status_code == 202, response.text
        services = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers())
        pg_env.tx.pool.run(process_once(services, owner_id="force-publication", kinds=["skill.validate"]))
    row = candidate(pg_env, cid)
    assert row["status"] == "published" and row["published_version"]
    if mode == "force":
        assert row["decision"]["validation_verdict"] == "not_run"
    else:
        assert "validation_verdict" not in row["decision"]
    publication = row["decision"]["publication"]
    assert (publication["origin"], publication["trigger"], publication["approval"], publication["reason"]) == (
        "te_original", "manual", "confirmed", reason,
    )
    assert row["evaluation"] == evaluation and row["verdict"] == "inconclusive"


def test_failed_automatic_publication_keeps_reviewable_candidate_and_original_checklist(pg_env, tmp_path, monkeypatch):
    cid = seed_candidate(pg_env)

    async def evaluate(job, config):
        return {"status": "evaluated", "verdict": "reject", "validation_method": "full_ab",
                "checklist": {"candidate": {"total": 3, "unmet_count": 1, "all_satisfied": False}}}

    services = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers(),
                              extras={"config_repo": ConfigRepository(pg_env.tx), "skill_replay": evaluate})
    with _pod(pg_env, tmp_path, monkeypatch, pod="confirm-after-reject") as client:
        _login(client, bootstrap=True)
        url = f"/api/skill-candidates/{cid}"
        for mode, expected in [("auto", "open"), ("confirm", "published")]:
            response = client.post(url + "/validate", headers=H, json={"mode": mode, "candidate_revision": 1})
            assert response.status_code == 202, response.text
            pg_env.tx.pool.run(process_once(services, owner_id="review-worker", kinds=["skill.validate"]))
            row = candidate(pg_env, cid)
            assert row["status"] == expected
            assert row["verdict"] == "reject"
        detail = client.get(url + "/detail", headers=H).json()
        publication = detail["publication"]
        assert (publication["verification"], publication["origin"], publication["approval"]) == (
            "failed", "te_original", "confirmed",
        )
        assert len(publication["runs"]) == 1 and publication["runs"][0]["outcome"] == "failed"


def test_experience_note_publishes_only_after_same_revision_review(pg_env, tmp_path, monkeypatch):
    repository = SkillLibraryRepository(pg_env.tx)
    entry = _skill_md("demo", "Use the normal workflow.\n\nFor optional notes, see `References/Experience/`.")
    path = "References/Experience/usage.md"
    note = b"# Optional technique\nUse a sample for long drafts."
    _run(pg_env, "default", lambda conn: repository.commit_bundle(
        conn, tenant_id="default", name="demo", bundle={"SKILL.md": entry},
        mutation_id="seed-skill", limits=BundleLimits(),
    ))

    async def unexpected_replay(*args):
        pytest.fail("Experience notes do not need replay")

    services = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers(),
                              extras={"config_repo": ConfigRepository(pg_env.tx), "skill_replay": unexpected_replay})
    with _pod(pg_env, tmp_path, monkeypatch, pod="note-review") as client:
        _login(client, bootstrap=True)
        staged = client.post("/api/skills/demo/files", headers=H, json={
            "files": [{"path": path, "content_b64": base64.b64encode(note).decode()}],
        })
        assert staged.status_code == 200, staged.text
        assert staged.json()["status"] == "candidate_created"
        cid = staged.json()["candidate_id"]
        url = f"/api/skill-candidates/{cid}"
        assert client.post(url + "/validate", headers=H, json={"mode": "auto"}).status_code == 409
        accepted = client.post(url + "/evaluate", headers=H, json={})
        assert accepted.status_code == 202, accepted.text
        pg_env.tx.pool.run(process_once(services, owner_id="note-review", kinds=["skill.validate"]))
        reviewed = candidate(pg_env, cid)
        assert reviewed["evaluation"]["validation_method"] == "experience_only"
        assert reviewed["status"] == "open" and not reviewed["published_version"]
        accepted = client.post(url + "/validate", headers=H, json={"mode": "auto", "candidate_revision": 1})
        assert accepted.status_code == 202, accepted.text
        pg_env.tx.pool.run(process_once(services, owner_id="note-publish", kinds=["skill.validate"]))
    assert candidate(pg_env, cid)["status"] == "published"
    head, actual = _run(pg_env, "default", lambda conn: repository.read_current_bundle(conn, "demo"))
    assert head["version"] == 2
    assert actual == {"SKILL.md": entry.encode() if isinstance(entry, str) else entry, path: note}


@pytest.mark.parametrize("changed_after_acceptance", [False, True])
def test_legacy_force_command_is_blocked_without_publishing(pg_env, changed_after_acceptance):
    from team_skills.evolution.candidate_pipeline import enqueue_validation

    cid = seed_candidate(pg_env)
    services = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers(),
                              extras={"config_repo": ConfigRepository(pg_env.tx)})

    async def prepare(conn):
        payload = {"candidate_id": cid, "revision": 1, "mode": "force", "skill_name": "demo",
                   "actor": "admin", "config_revision": 1}
        await enqueue_validation(conn, services, "default", "legacy-force", payload, payload)
        if changed_after_acceptance:
            await CandidateRepository(pg_env.tx).revise_content(
                conn, tenant_id="default", candidate_id=cid, bundle={"SKILL.md": _skill_md("demo", "new body")},
                limits=BundleLimits(), actor="admin", expected_revision=1,
            )

    _run(pg_env, "default", prepare)
    pg_env.tx.pool.run(process_once(services, owner_id="publish-worker", kinds=["skill.validate"]))
    row = candidate(pg_env, cid)
    command = _run(pg_env, "default", lambda c: EvolutionRepository(pg_env.tx).command(c, "legacy-force"))
    assert command["result"]["status"] == ("stale" if changed_after_acceptance else "blocked")
    assert row["status"] == "open" and not row["published_version"]


@pytest.mark.parametrize("mode,method", [("force", "full_ab"), ("auto", "experience_review")])
def test_pending_cloud_publish_cannot_bypass_replay(pg_env, mode, method):
    from team_skills.evolution.cloud_publication import guard

    cid = seed_candidate(pg_env)
    repo = CandidateRepository(pg_env.tx)

    async def check(conn):
        await repo.record_verdict(
            conn, tenant_id="default", candidate_id=cid, revision=1, verdict="accept",
            evaluation={"recommended_publish": True, "replay": {"validation_method": method}},
        )
        await repo.transition(conn, tenant_id="default", candidate_id=cid, to_status="validating",
                              actor="test", expected_revision=1, validate_task_id="pending-cloud")
        with pytest.raises(CandidateStateError, match="full A/B replay"):
            await guard(conn, pg_env.tx, SimpleNamespace(task_id="pending-cloud"), {
                "metadata": {"candidate_id": cid, "revision": 1, "publish_mode": mode},
            })

    _run(pg_env, "default", check)


def test_new_skill_review_uses_its_active_source_group_evidence(pg_env, monkeypatch):
    services = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers(),
                              extras={"config_repo": ConfigRepository(pg_env.tx)})

    async def chat(messages, **kwargs):
        payload = json.loads(messages[1]["content"])
        assert [e["id"] for e in payload["evidence"]] == ["source"]
        return json.dumps({
            "method": "full_ab", "verdict": "accept", "scope": "工具参数约束",
            "reason": "The source group supports the new Skill", "evidence_refs": ["source"], "issues": [],
        })

    async def model(*args, **kwargs):
        return SimpleNamespace(chat=chat)

    monkeypatch.setattr("team_skills.evolution.model.model_for", model)

    async def seed_and_accept(conn):
        repo = EvolutionRepository(pg_env.tx)
        await repo.record_evidence(
            conn, tenant_id="default", name="__no_skill__",
            sessions=[{"session_id": sid, "content_hash": "a" * 64, "_summary": "Tool parameter contract"}
                      for sid in ("source", "archived", "unrelated")],
        )
        await repo.archive_evidence(conn, "__no_skill__", "archived", "manual update")
        item = await CandidateRepository(pg_env.tx).create(
            conn, tenant_id="default", skill_name="new-tool-guide",
            bundle={"SKILL.md": _skill_md("new-tool-guide")}, limits=BundleLimits(), proposed_action="create",
            detail={"evolution_context": {"skill_name": "__no_skill__"},
                    "session_ids": ["source", "archived"]},
        )
        config = await load_skills_config(services.extras["config_repo"], conn)
        command = await submit_validation(
            conn, services, tenant_id="default", candidate_id=item["candidate_id"],
            command_id="review-new-skill", config=config, actor="admin", revision=1, mode="evaluate",
        )
        assert [e["session_id"] for e in command["payload"]["evidence"]] == ["source"]
        return item

    original = _run(pg_env, "default", seed_and_accept)
    pg_env.tx.pool.run(process_once(services, owner_id="review-worker", kinds=["skill.validate"]))
    row = candidate(pg_env, original["candidate_id"])
    assert row["status"] == "open"
    assert row["verdict"] == "inconclusive"
    assert row["revision"] == original["revision"] and row["tree_sha256"] == original["tree_sha256"]
    assert row["evaluation"]["replay"]["assessment"]["evidence_refs"] == ["source"]


def test_reuse_requires_matching_candidate_task_materials_and_execution_config(pg_env):
    fixed = spec()
    job = skill_job_from_spec(fixed)
    job.update(job_id="same-candidate", candidate_revision=2, skill_ids=["demo"],
               replay_config={"revision": 1, "config": {"timeout_seconds": 600}},
               replay_adapter={"revision": "fake-v1"}, ma_records={})
    result = evaluate_spec(fixed, host=Host(), judge=judge)

    async def store(conn):
        repo = ReplayRepository(pg_env.tx)
        await repo.accept(conn, tenant_id="default", domain="skill", run_id="old-run",
                          subject_id="demo", request={"id": "original"}, payload={"job": job})
        await repo.save_case(conn, tenant_id="default", domain="skill", run_id="old-run",
                             case=job["replay_cases"][0], result=result)
        reused = await repo.reusable_candidate_cases(conn, {**job, "validation_method": "candidate_execution"})
        assert reused and next(iter(reused.values()))["reused_from"] == "old-run"
        for field, replacement in (
            ("candidate_revision", 3), ("candidate_skill", {}), ("current_skill", {}),
            ("replay_config", {"revision": 2}), ("replay_adapter", {"revision": "fake-v2"}),
            ("replay_prompt_hashes", {"replay_checklist": "changed"}),
            ("ma_records", {"changed": {"runtime_hash": "new"}}),
        ):
            changed = copy.deepcopy(job)
            changed[field] = replacement
            assert await repo.reusable_candidate_cases(conn, changed) == {}
        changed = copy.deepcopy(job)
        changed["replay_cases"][0]["query"] = "Different task"
        assert await repo.reusable_candidate_cases(conn, changed) == {}
        changed = copy.deepcopy(job)
        changed["replay_cases"][0]["checks"][0]["text"] = "Different scope"
        assert await repo.reusable_candidate_cases(conn, changed) == {}
        old_job = {**job, "candidate_revision": 1}
        legacy = copy.deepcopy(result)
        for pair in legacy["cases"]:
            for branch in ("baseline", "candidate"):
                pair[branch].pop("disclosure_policy")
        await repo.accept(conn, tenant_id="default", domain="skill", run_id="legacy-batch-run",
                          subject_id="demo", request={"id": "legacy"}, payload={"job": old_job})
        await repo.save_case(conn, tenant_id="default", domain="skill", run_id="legacy-batch-run",
                             case=old_job["replay_cases"][0], result=legacy)
        assert await repo.reusable_candidate_cases(conn, old_job) == {}
    _run(pg_env, "default", store)
