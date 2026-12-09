import pytest

from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.config import BundleLimits
from team_skills.evolution.rebase import merge_bundle
from team_skills.evolution.repository import EvolutionRepository, digest
from team_skills.handlers import register_handlers
from team_skills.library.repository import SkillLibraryRepository
from teamEvolver.runtime.services import build_services
from teamEvolver.runtime.worker import process_once
from tests.support.app import H, _login, _pod
from tests.support.postgres import _run
from tests.support.skills import _skill_md


def test_fusion_preserves_disjoint_markdown_and_binary_changes():
    base = {"SKILL.md": b"# Steps\r\nFirst\r\nSecond\r\n", "image.png": b"old\xff", "retired.md": b"old"}
    latest = {**base, "SKILL.md": b"# Steps\r\nNew first\r\nSecond\r\n", "image.png": b"new\xff"}
    proposal = {"SKILL.md": b"# Steps\r\nFirst\r\nNew second\r\n", "image.png": base["image.png"]}
    assert merge_bundle(base, latest, proposal) == {
        "SKILL.md": b"# Steps\r\nNew first\r\nNew second\r\n", "image.png": b"new\xff",
    }
    with pytest.raises(CandidateStateError, match=r"both changed: SKILL.md, image.png"):
        merge_bundle(base, latest, {**proposal, "SKILL.md": b"# Steps\r\nOther first\r\nSecond\r\n",
                                    "image.png": b"candidate\xff"})


@pytest.mark.postgres
def test_replacement_candidate_hides_old_drafts_but_keeps_later_manual_drafts(pg_env, tmp_path, monkeypatch):
    tenant, name = "default", "demo"
    library, history, candidates = (
        SkillLibraryRepository(pg_env.tx), EvolutionRepository(pg_env.tx), CandidateRepository(pg_env.tx),
    )
    doc = _skill_md(name)
    path = "references/experience/Current Topic.md"
    body = "# Current Topic\n\nCheck the rendered preview."
    topic_sources = [{"path": path, "sources": [{"session_id": "current", "turn": 1}]}]

    async def seed(conn):
        await library.commit_bundle(conn, tenant_id=tenant, name=name, bundle={"SKILL.md": doc},
                                    mutation_id="baseline", limits=BundleLimits())
        for label, title, when in [
            ("previous", "Expired draft", "2026-12-01"),
            ("manual", "Later manual draft", "2026-12-10"),
        ]:
            command = f"experience:{label}"
            await history.accept(conn, tenant_id=tenant, command_id=command, kind="skill.experience",
                                 request={}, payload={"target_skill": name})
            await history.finish(conn, command, {"notes": [{
                "path": f"references/experience/{title}.md", "markdown": f"# {title}\n\nVerify the timing.",
                "sources": [{"session_id": label, "turn": 1}],
            }]})
            await conn.execute("UPDATE skill_commands SET created_at=$1::text::timestamptz WHERE command_id=$2",
                               when, command)
        return await candidates.create(
            conn, tenant_id=tenant, skill_name=name, bundle={"SKILL.md": doc, path: body.encode()},
            limits=BundleLimits(), base_version=1,
            detail={"experience_batch": {"topic_paths": [path], "sources": topic_sources,
                                         "candidate_draft_cutoff": "2026-12-09T00:00:00+00:00"}},
        )

    candidate = _run(pg_env, tenant, seed)
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        rows = client.get("/api/skill-evolution/experience/drafts", headers=H).json()["drafts"]
    assert {row["title"]: row["status"] for row in rows} == {
        "Current Topic": "candidate", "Later manual draft": "ready_for_review",
    }
    assert next(row for row in rows if row["status"] == "candidate")["target_candidate_id"] == candidate["candidate_id"]


@pytest.mark.postgres
@pytest.mark.parametrize("candidate_state", ["open", "validating", "none", "legacy"])
def test_experience_batch_uses_one_publication(pg_env, tmp_path, monkeypatch, candidate_state):
    tenant, name = "default", "demo"
    repo = CandidateRepository(pg_env.tx)
    library = SkillLibraryRepository(pg_env.tx)
    history = EvolutionRepository(pg_env.tx)
    doc = _skill_md(name) + b"\nOptional reference: References/Experience/\n"
    proposal = doc + b"\nAdd a formal workflow rule.\n"
    notes = [{"path": f"References/Experience/{title}.md", "markdown": f"# {title}\n\n{body}",
              "sources": [{"session_id": "session-1", "turn": turn}]}
             for turn, (title, body) in enumerate([("preview", "Try a preview."), ("audio", "Check audio cues.")], 1)]
    legacy = [{**note, "path": f"References/Experience/note-{i:016x}.md"} for i, note in enumerate(notes)]
    expected_notes = {note["path"].lower(): note["markdown"].encode() for note in notes}

    async def seed(conn):
        await library.commit_bundle(conn, tenant_id=tenant, name=name, bundle={"SKILL.md": doc},
                                    mutation_id="baseline", limits=BundleLimits())
        item = None
        if candidate_state != "none":
            initial = {"SKILL.md": proposal}
            if candidate_state == "legacy":
                initial[legacy[0]["path"]] = legacy[0]["markdown"].encode()
            item = await repo.create(conn, tenant_id=tenant, skill_name=name, bundle=initial,
                                     limits=BundleLimits(), base_version=1)
            await repo.set_marks(conn, tenant_id=tenant, candidate_id=item["candidate_id"],
                                 changes={"reviewed": True}, actor="console")
        await history.accept(conn, tenant_id=tenant, command_id="evolve:example", kind="skill.evolve",
                             request={}, payload={})
        await history.save_branch(conn, tenant_id=tenant, command_id="evolve:example",
                                  key=f"__experience__:{name}", session_ids=["session-1"], result={"notes": legacy})
        await history.accept(conn, tenant_id=tenant, command_id="evolve:review", kind="skill.evolve",
                             request={}, payload={})
        await history.save_branch(
            conn, tenant_id=tenant, command_id="evolve:review", key=f"__experience__:{name}",
            session_ids=["session-1"], result={"requires_scope_review": True, "notes": [{
                **notes[0], "markdown": "# Unapproved draft\n\nDo another stage's work.",
            }]},
        )
        return item["candidate_id"] if item else ""

    cid = _run(pg_env, tenant, seed)
    url = f"/api/skill-candidates/{cid}"
    drafts_url = "/api/skill-evolution/experience/drafts"

    async def replay(job, config):
        return {"verdict": "accept", "validation_method": "full_ab", "ab_verdict": "accept",
                "ab_completed": 2, "runtime_gate": {"status": "passed"}}

    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        old_job = ""
        if candidate_state == "validating":
            original_run = client.post(url + "/validate", headers={**H, "Idempotency-Key": "r1"},
                                       json={"candidate_revision": 1})
            assert original_run.status_code == 202, original_run.text
            old_job = original_run.json()["job_id"]
        drafts = client.get(drafts_url, headers=H).json()["drafts"]
        assert sorted(draft["status"] for draft in drafts) == (
            ["candidate", "ready_for_review"] if candidate_state == "legacy" else ["ready_for_review"] * 2
        )
        assert {draft["target_candidate_id"] for draft in drafts} == {cid}
        ids = [digest([name, "", note["markdown"]]) for note in notes]
        receipt = client.post(drafts_url + "/publish", headers=H, json={
            "skill_name": name, "draft_ids": ids,
        })
        assert receipt.status_code == 200, receipt.text
        retry = client.post(drafts_url + "/publish", headers=H, json={"skill_name": name, "draft_ids": ids[::-1]})
        assert retry.status_code == 200, retry.text
        if not cid:
            cid = receipt.json()["candidate_id"]
            assert receipt.json()["status"] == "candidate_created"
            assert retry.json()["status"] == "candidate_unchanged"
            assert _run(pg_env, tenant, lambda c: library.get_skill(c, name))["version"] == 1
            result = client.post(f"/api/skill-candidates/{cid}/validate", headers=H,
                                 json={"mode": "force", "candidate_revision": 1})
            assert result.status_code == 202, result.text
            worker = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers())
            pg_env.tx.pool.run(process_once(worker, owner_id="fusion-test", kinds=("skill.validate",)))
            job = _run(pg_env, tenant, lambda c: history.command(c, result.json()["job_id"]))["result"]
            assert job["status"] == "published" and job["validation_verdict"] == "not_run"
            head, published = _run(pg_env, tenant, lambda c: library.read_current_bundle(c, name))
            assert head["version"] == 2
            assert published == {
                "SKILL.md": doc.replace(b"References/Experience/", b"references/experience/"), **expected_notes,
            }
            return
        assert receipt.json() == {"status": "merged_into_candidate", "accepted": False,
                                  "candidate_id": cid, "candidate_revision": 2}
        assert retry.json()["status"] == "candidate_unchanged" and retry.json()["candidate_revision"] == 2
        assert _run(pg_env, tenant, lambda c: library.get_skill(c, name))["version"] == 1
        assert {draft["status"] for draft in client.get(drafts_url, headers=H).json()["drafts"]} == {"candidate"}
        worker = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers(),
                                extras={"skill_replay": replay})
        if old_job:
            pg_env.tx.pool.run(process_once(worker, owner_id="fusion-test", kinds=("skill.validate",)))
            old_result = _run(pg_env, tenant, lambda c: history.command(c, old_job))["result"]
            assert old_result["status"] == "stale"
        rejected = client.post(url + "/validate", headers=H, json={"candidate_revision": 1})
        assert rejected.status_code == 409, rejected.text
        evaluated = client.post(url + "/validate", headers={**H, "Idempotency-Key": "r2"},
                                json={"candidate_revision": 2})
        assert evaluated.status_code == 202, evaluated.text
        details = client.get(url + "/detail", headers=H).json()
        assert details["candidate_revision"] == 2 and details["base_version"] == 1
        assert not details["feedback"]["reviewed"] and details["user_modified"]
        pg_env.tx.pool.run(process_once(worker, owner_id="fusion-test", kinds=("skill.validate",)))

    bundle = _run(pg_env, tenant, lambda c: repo.read_bundle(c, cid))
    assert bundle == {
        "SKILL.md": proposal.replace(b"References/Experience/", b"references/experience/"), **expected_notes,
    }
    command = _run(pg_env, tenant, lambda c: history.command(c, evaluated.json()["job_id"]))
    assert command["payload"]["base_version"] == 1 and command["payload"]["revision"] == 2
    assert command["payload"]["validation_method"] == "full_ab" and command["result"]["status"] == "published"
    head, published = _run(pg_env, tenant, lambda c: library.read_current_bundle(c, name))
    assert head["version"] == 2 and published == bundle
