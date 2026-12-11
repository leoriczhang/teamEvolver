import pytest

from team_skills.candidates.change_selection import compile_groups, review_groups
from team_skills.candidates.repository import CandidateRepository
from team_skills.config import BundleLimits
from team_skills.evolution.change_review import candidate_review_groups, prepare_selection
from team_skills.handlers import register_handlers
from team_skills.library.bundle import bundle_tree_sha256
from team_skills.library.experience_index import sync_experience_index
from team_skills.library.repository import SkillLibraryRepository
from teamEvolver.runtime.services import build_services
from teamEvolver.runtime.worker import process_once
from tests.support.app import H, _login, _pod
from tests.support.postgres import _run
from tests.support.skills import _skill_md


def test_business_group_keeps_same_file_and_cross_file_changes_together():
    old_body = "Use a short report.\r\n\r\nKeep this line.\r\n\r\nPut the summary first."
    new_body = "Cite sources in references/source.md.\r\n\r\nKeep this line.\r\n\r\nPut the summary last."
    base = {"SKILL.md": _skill_md("demo", old_body), "references/existing.md": b"Unchanged"}
    candidate = {**base, "SKILL.md": _skill_md("demo", new_body), "references/source.md": b"Source template."}
    declarations = [
        {"title": "Cite sources", "reason": "Numbers need a source", "changes": [
            {"path": "SKILL.md", "excerpt": "Cite sources"}, {"path": "references/source.md"},
        ]},
        {"title": "Move summary", "reason": "", "changes": [{"path": "SKILL.md", "excerpt": "summary last"}]},
    ]
    manifest = compile_groups(base, candidate, declarations)
    assert not compile_groups(base, candidate, declarations[:1])
    assert not compile_groups(base, candidate, [*declarations, declarations[0]])
    assert not compile_groups(base, candidate, [
        {**declarations[0], "changes": declarations[0]["changes"][:1]},
        {**declarations[1], "changes": [*declarations[1]["changes"], {"path": "references/source.md"}]},
    ])
    groups = review_groups(base, candidate, manifest)
    assert [group["paths"] for group in groups] == [["SKILL.md", "references/source.md"], ["SKILL.md"]]
    assert not review_groups(base, {**candidate, "references/source.md": b"Changed after review"}, manifest)
    rebuilt, update = prepare_selection(
        {"skill_name": "demo", "revision": 7, "tree_sha256": bundle_tree_sha256(candidate),
         "detail": {"change_group_manifest": manifest}},
        base, candidate, [groups[0]["id"]], BundleLimits(),
    )
    assert rebuilt == {
        **base, "SKILL.md": _skill_md("demo", new_body.replace("summary last", "summary first")),
        "references/source.md": b"Source template.",
    }
    assert update["change_selection"]["excluded"][0]["title"] == "Move summary"


def test_experience_index_is_rebuilt_from_the_notes_that_remain():
    kept = "references/experience/Sources.md"
    skipped = "references/experience/Ordering.md"
    base = {"SKILL.md": _skill_md("demo", "Write a weekly report.")}
    source = {kept: b"# Sources\nCheck the original numbers.", skipped: b"# Ordering\nMove summary last."}
    candidate = sync_experience_index({**base, **source}, base)
    detail = {"experience_batch": {"sources": [
        {"path": path, "sources": [{"session_id": path, "turn": 1}]} for path in source
    ]}}
    groups = candidate_review_groups(detail, base, candidate)
    group = next(group for group in groups if kept in group["paths"])
    assert group["paths"] == ["SKILL.md", kept]
    result, _ = prepare_selection(
        {"skill_name": "demo", "revision": 1, "tree_sha256": bundle_tree_sha256(candidate), "detail": detail},
        base, candidate, [group["id"]], BundleLimits(),
    )
    assert result == sync_experience_index({**base, kept: source[kept]}, base)
    assert kept.encode() in result["SKILL.md"] and skipped.encode() not in result["SKILL.md"]
    manual = {**candidate, "SKILL.md": candidate["SKILL.md"].replace(b"weekly report", b"monthly report")}
    assert not candidate_review_groups(detail, base, manual)


@pytest.mark.postgres
def test_preview_and_apply_selected_notes_then_publish_only_the_validated_revision(pg_env, tmp_path, monkeypatch):
    tenant = "default"
    repo, library = CandidateRepository(pg_env.tx), SkillLibraryRepository(pg_env.tx)
    kept = "references/experience/Sources.md"
    skipped = "references/experience/Ordering.md"
    base = {"SKILL.md": _skill_md("demo", "Optional: read references/experience/ as needed.")}
    proposal = {**base, kept: b"# Sources\nCheck the original numbers.", skipped: b"# Ordering\nMove summary last."}

    async def seed(conn):
        await library.commit_bundle(conn, tenant_id=tenant, name="demo", bundle=base,
                                    mutation_id="baseline", limits=BundleLimits())
        candidate = await repo.create(
            conn, tenant_id=tenant, skill_name="demo", bundle=proposal, limits=BundleLimits(), base_version=1,
            detail={
                "experience_batch": {"sources": [
                    {"path": kept, "sources": [{"session_id": "sources", "turn": 1}]},
                    {"path": skipped, "sources": [{"session_id": "ordering", "turn": 2}]},
                ], "incorporated": {"draft-sources": kept, "draft-ordering": skipped}},
            },
        )
        return candidate["candidate_id"]

    candidate_id = _run(pg_env, tenant, seed)
    url = f"/api/skill-candidates/{candidate_id}"
    worker = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers())

    def run_worker():
        pg_env.tx.pool.run(process_once(worker, owner_id="selected-changes", kinds=("skill.validate",)))

    with _pod(pg_env, tmp_path, monkeypatch, pod="selected-changes") as client:
        _login(client, bootstrap=True)
        assert client.post(url + "/evaluate", headers=H, json={}).status_code == 202
        run_worker()
        detail = client.get(url + "/detail", headers=H).json()
        assert detail["evaluation"]["recommended_publish"]
        keep = next(group["id"] for group in detail["change_groups"] if group["paths"] == [kept])
        request = {"candidate_revision": 1, "selected_change_ids": [keep]}
        preview = client.post(url + "/changes/preview", headers=H, json=request)
        assert preview.status_code == 200, preview.text
        assert preview.json()["bundle_diff"]["changed_count"] == 1
        assert _run(pg_env, tenant, lambda conn: repo.read_bundle(conn, candidate_id)) == proposal
        mismatch = client.put(url + "/changes", headers=H, json={**request, "preview_tree_sha256": "0" * 64})
        assert mismatch.status_code == 409, mismatch.text
        body = {**request, "preview_tree_sha256": preview.json()["bundle_diff"]["after_tree_sha256"]}
        applied = client.put(url + "/changes", headers=H, json=body)
        assert applied.status_code == 200, applied.text
        updated = applied.json()
        assert updated["job_id"] == candidate_id and updated["candidate_revision"] == 2
        assert not updated["evaluation"] and not updated["recommended_publish"]
        assert updated["change_selections"][0]["excluded"][0]["title"] == "Ordering"
        assert updated["experience_batch"]["incorporated"] == {"draft-sources": kept}
        assert updated["session_ids"] == ["sources"]
        assert client.put(url + "/changes", headers=H, json=body).status_code == 409
        assert client.post(url + "/validate", headers=H, json={
            "mode": "confirm", "candidate_revision": 2,
        }).status_code == 409
        assert _run(pg_env, tenant, lambda conn: library.read_current_bundle(conn, "demo"))[1] == base
        assert client.post(url + "/evaluate", headers=H, json={}).status_code == 202
        run_worker()
        accepted = client.post(url + "/validate", headers=H, json={"mode": "auto", "candidate_revision": 2})
        assert accepted.status_code == 202, accepted.text
        run_worker()

    head, published = _run(pg_env, tenant, lambda conn: library.read_current_bundle(conn, "demo"))
    assert head["version"] == 2
    assert published == {**base, kept: proposal[kept]}
