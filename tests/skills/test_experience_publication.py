"""Publication follows the actual bundle diff and verification evidence."""
import pytest

from team_skills.evolution.kernel.bundle_changes import materialize_bundle_changes
from team_skills.evolution.kernel.helpers import parse_skill_content
from team_skills.library.bundle import candidate_skill_bundle
from team_skills.library.experience_index import HEADING
from team_skills.library.publication_policy import experience_only, experience_review_errors, full_ab_passed
from team_skills.library.repository import SkillVersionConflict, require_validated_update

ENTRY = b"---\nname: demo\ndescription: A demo skill\n---\n\nFor optional notes, see `references/experience/`.\n"
NOTE = "references/experience/usage.md"
BEFORE = {"SKILL.md": ENTRY, "scripts/run.py": b"print('hello')\n"}


def test_note_edit_keeps_original_entrypoint_and_requires_review():
    seed = parse_skill_content("demo", ENTRY.decode())
    _, diff = materialize_bundle_changes(
        seed, current_bundle=BEFORE,
        file_changes=[{"path": NOTE, "operation": "upsert", "content": "# Example", "reason": "Session evidence"}],
        editable_paths=[], extensions=["md"], max_file_bytes=1000, allow_delete=True,
    )
    assert [entry["path"] for entry in diff["files"] if entry["status"] != "unchanged"] == [NOTE]
    after = {**BEFORE, NOTE: b"# Example"}
    assert experience_only(BEFORE, after)
    with pytest.raises(SkillVersionConflict, match="lightweight checks"):
        require_validated_update(BEFORE, after, "workbench", {})
    require_validated_update(BEFORE, after, "candidate-review", {
        "candidate_id": "notes", "validation_method": "experience_only", "validation_verdict": "accept",
    })


def test_independent_review_cannot_publish_a_formal_edit_or_a_first_entry():
    review = {"review_type": "experience_review", "experience": {
        "sources": [{"path": NOTE, "sources": [{"session_id": "s1", "turn": 2}]}],
    }}
    require_validated_update(BEFORE, {**BEFORE, NOTE: b"# Example"}, "experience-review", review)
    with pytest.raises(SkillVersionConflict, match="full A/B replay"):
        require_validated_update(BEFORE, {**BEFORE, "SKILL.md": ENTRY + b"\nNew rule", NOTE: b"# Example"},
                                 "experience-review", review)
    with pytest.raises(SkillVersionConflict, match="full A/B replay"):
        require_validated_update({**BEFORE, "SKILL.md": b"Original workflow"},
                                 {**BEFORE, NOTE: b"# Example"}, "experience-review", review)


@pytest.mark.parametrize("path", ("SKILL.md", "scripts/run.py", "references/unrelated/usage.md",
                                  "References/Experience/asset.json"))
def test_mixed_or_outside_changes_cannot_use_the_note_gate(path):
    before = {**BEFORE, NOTE: b"Example"}
    after = {**BEFORE, path: (ENTRY + b"\nRun this check by default.\n") if path == "SKILL.md" else b"updated"}
    assert not experience_only(before, after)
    with pytest.raises(SkillVersionConflict):
        require_validated_update(before, after, "candidate-review", {
            "candidate_id": "mixed", "validation_method": "experience_only", "validation_verdict": "accept",
        })


def test_operator_release_may_skip_replay_only_with_a_recorded_decision():
    after = {**BEFORE, "SKILL.md": ENTRY + b"\n\nOptional: see `references/experience/`.\n", NOTE: b"# Example"}
    with pytest.raises(SkillVersionConflict):
        require_validated_update(BEFORE, after, "operator-release", {"operator_replay_skipped": True})
    with pytest.raises(SkillVersionConflict):
        require_validated_update(BEFORE, after, "workbench", {
            "operator_replay_skipped": True, "operator_decision": "Publish experience without replay",
        })
    require_validated_update(BEFORE, after, "operator-release", {
        "operator_replay_skipped": True, "operator_decision": "Publish experience without replay",
    })
    secret = {**after, NOTE: b"password: example_123456"}
    with pytest.raises(SkillVersionConflict):
        require_validated_update(BEFORE, secret, "operator-release", {
            "operator_replay_skipped": True, "operator_decision": "Publish experience without replay",
        })


def test_checks_require_optional_pointer_and_reject_duplicate_or_secret_notes():
    mandatory = {**BEFORE, "SKILL.md": b"Always execute `References/Experience/`.", NOTE: b"Example"}
    assert any("optional" in msg for msg in experience_review_errors(BEFORE, mandatory))
    assert experience_review_errors(BEFORE, {**BEFORE, NOTE: b"# Example"}) == []
    assert experience_review_errors(BEFORE, {**BEFORE, NOTE: b"\xff"})
    assert experience_review_errors(BEFORE, {**BEFORE, NOTE: b"password: example_123456"})
    assert experience_review_errors(BEFORE, {**BEFORE, NOTE: b"Example", "references/experience/copy.md": b"Example\n"})


def test_case_migration_preserves_native_references_and_requires_replay_for_entrypoint():
    from team_skills.evolution.experience.notes import review_bundle

    legacy = "References/Experience/usage.md"
    baseline = {**BEFORE, "SKILL.md": ENTRY.replace(b"references/experience", b"References/Experience"),
                legacy: b"# Usage\n", "references/contracts.md": b"# Native references\n"}
    migrated, status = review_bundle(baseline, [], max_file_bytes=4000, add_entry=True)
    assert status == "ready_for_review"
    assert migrated == {**BEFORE, NOTE: b"# Usage\n", "references/contracts.md": b"# Native references\n"}
    assert not experience_only(baseline, migrated)
    assert not experience_review_errors(baseline, migrated)
    bundle, status = review_bundle({**baseline, NOTE: b"# Different"}, [], max_file_bytes=4000, add_entry=True)
    assert bundle is None and NOTE in status


def test_replay_acceptance_requires_completed_pairs_and_passed_runtime():
    report = {"validation_method": "full_ab", "verdict": "accept", "ab_verdict": "accept",
              "ab_completed": 2, "runtime_gate": {"status": "passed"}}
    assert full_ab_passed(report)
    for override in ({"validation_method": "candidate_execution"}, {"ab_completed": 0}, {"ab_verdict": "inconclusive"},
                     {"runtime_gate": {"status": "inconclusive"}}):
        assert not full_ab_passed({**report, **override})


def test_existing_hash_notes_are_renamed_without_overwriting_and_links_follow():
    from team_skills.evolution.experience.notes import normalize_experience_paths

    legacy = "References/Experience/note-1234567890abcdef.md"
    existing = "references/experience/Check-timing.md"
    note = b"# Check timing\n\nExisting archive body\n"
    bundle, renamed = normalize_experience_paths({
        legacy: note,
        existing: b"# Check timing\n\nDifferent content\n",
        "SKILL.md": b"Optional: [note](References/Experience/note-1234567890abcdef.md#check-timing)",
        "references/list.md": b"[note](experience/note-1234567890abcdef.md)",
    })
    target = "references/experience/Check-timing-2.md"
    assert renamed[legacy] == target
    assert legacy not in bundle and bundle[target] == note
    assert bundle[existing].endswith(b"Different content\n")
    assert f"({target}#check-timing)".encode() in bundle["SKILL.md"]
    assert b"(experience/Check-timing-2.md)" in bundle["references/list.md"]
    assert normalize_experience_paths(bundle) == (bundle, {})


def test_experience_staging_keeps_a_single_scene_footer_with_working_links():
    from team_skills.config import BundleLimits
    from team_skills.evolution.experience.staging import _apply

    terrain = "references/experience/地形研判.md"
    baseline = {
        "SKILL.md": ENTRY + f"\n{HEADING}\n\n- [`{NOTE}`]({NOTE})　适用场景：人工细化的原场景。\n".encode(),
        NOTE: "# Existing\n\n适用：原适用条件。\n".encode(),
    }
    ops = [{"path": terrain, "action": "create", "markdown": (
        "# 地形研判\n\n## 适用情形\n\n地图是历史跨海撤退的主要讲解画面。\n\n## 做法\n\n检查真实高差。\n"
    )}]
    after = _apply(baseline, ops, BundleLimits())
    md = after["SKILL.md"].decode()
    assert md.count(HEADING) == 1
    assert "人工细化的原场景。" in md
    assert md.rstrip().endswith(f"({terrain})　适用场景：地图是历史跨海撤退的主要讲解画面。")
    assert "检查真实高差" not in md
    assert _apply(after, ops, BundleLimits()) == after
    assert not experience_only(baseline, after)

    updated = _apply(after, [{"path": terrain, "action": "update", "markdown": (
        "# 地形研判\n\n适用情形：历史撤退或航运路线以地图为主画面。\n\n做法：核对真实高差。\n"
    )}], BundleLimits())
    content = updated["SKILL.md"].decode()
    assert content.count(f"({terrain})") == 1
    assert "历史撤退或航运路线以地图为主画面。" in content
    assert "地图是历史跨海撤退的主要讲解画面。" not in content

    seed = parse_skill_content("demo", updated["SKILL.md"].decode())
    seed["content"] += "\n\n## 正式步骤\n\n定路线前核对数据。\n"
    material, _ = materialize_bundle_changes(
        seed, current_bundle=updated, editable_paths=[terrain], extensions=["md"],
        file_changes=[{"path": terrain, "operation": "delete", "reason": "Absorbed into the workflow"}],
        max_file_bytes=4000, allow_delete=True,
    )
    final = candidate_skill_bundle(material)
    assert terrain not in final and terrain not in final["SKILL.md"].decode()
    assert "## 正式步骤" in material["content"].split(HEADING)[0]
    assert material["content"].rstrip().endswith("人工细化的原场景。")
