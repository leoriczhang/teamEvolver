"""Build an auditable Candidate revision from an administrator's selection."""

import asyncio

from team_skills.candidates.change_selection import (
    compile_groups,
    experience_addition_groups,
    manifest_for,
    projected_groups,
    recompose,
    resolve_groups,
    review_groups,
)
from team_skills.candidates.repository import CandidateStateError
from team_skills.evolution.experience.notes import experience_title
from team_skills.library.bundle import diff_skill_bundles
from team_skills.library.publication_policy import changed_paths, experience_directory, experience_review_errors
from team_skills.library.repository import SkillLibraryError, validate_bundle


async def plan_change_groups(conn, library, *, head, base, bundle, proposal):
    declarations = proposal.get("change_groups")
    if not head or not declarations:
        return {}
    if base is None:
        base = await library.read_version_bundle(conn, head["name"], head["version"])
    # Promotions can delete notes and transfer their source attribution.
    if any(map(experience_directory, changed_paths(base, bundle))):
        return {}
    return await asyncio.to_thread(compile_groups, base, bundle, declarations)


def candidate_group_manifest(detail, baseline, candidate):
    manifest = detail.get("change_group_manifest")
    if manifest and resolve_groups(baseline, candidate, manifest)[0]:
        return manifest
    notes = (detail.get("experience_batch") or {}).get("sources") or []
    titles = {row["path"]: experience_title(candidate[row["path"]].decode("utf-8", errors="replace"))
              for row in notes if row.get("sources") and row["path"] in candidate and row["path"] not in baseline}
    return experience_addition_groups(baseline, candidate, titles) if titles else {}


def candidate_review_groups(detail, baseline, candidate):
    return review_groups(baseline, candidate, candidate_group_manifest(detail, baseline, candidate))


def prepare_selection(item, baseline, candidate, selected_ids, limits):
    detail = item["detail"]
    current_manifest = candidate_group_manifest(detail, baseline, candidate)
    groups, parts = resolve_groups(baseline, candidate, current_manifest)
    if len(groups) < 2:
        raise CandidateStateError("此候选的改动无法独立采纳，请重新加载候选")
    known, chosen = {group["id"] for group in groups}, set(selected_ids)
    if not chosen < known:
        raise CandidateStateError("请选择当前候选中的部分改动")
    selected = [group for group in groups if group["id"] in chosen]
    excluded = [group for group in groups if group["id"] not in chosen]
    derived_index = bool(current_manifest.get("derived_index"))
    bundle = validate_bundle(
        item["skill_name"], recompose(baseline, selected, parts, derived_index=derived_index), limits,
    )
    if errors := experience_review_errors(baseline, bundle):
        raise SkillLibraryError("；".join(errors))
    diff = diff_skill_bundles(baseline, bundle)
    paths = changed_paths(baseline, bundle)
    if not paths:
        raise CandidateStateError("所选改动没有产生任何文件变化")
    reasons = {path: "；".join(group["reason"] for group in selected if path in group["paths"] and group["reason"])
               for path in paths}
    manifest = manifest_for(baseline, bundle, selected, derived_index=derived_index)
    # Repeated lines can align differently once a group is removed. Never
    # offer another selection unless the remaining parts still match exactly.
    if not resolve_groups(baseline, bundle, manifest)[0]:
        manifest = {}
    record = {"from_revision": item["revision"], "selected": projected_groups(selected),
              "excluded": projected_groups(excluded), "source_tree_sha256": item["tree_sha256"]}
    update = {
        "change_group_manifest": manifest, "change_selection": record, "bundle_diff": diff, "static_validation": {},
        "edit_summary": {}, "replay_preparation": {},
        "file_changes": [{"path": path, "operation": "upsert" if path in bundle else "delete", "reason": reasons[path]}
                         for path in sorted(paths)],
    }
    if batch := detail.get("experience_batch"):
        # Standalone note selection only removes new files; sources for
        # existing notes stay attached to the baseline bytes.
        batch = {**batch, "sources": [row for row in batch.get("sources", []) if row["path"] in bundle],
                 "incorporated": {key: path for key, path in batch.get("incorporated", {}).items() if path in bundle}}
        if "topic_paths" in batch:
            batch["topic_paths"] = [path for path in batch["topic_paths"] if path in bundle]
        update.update(experience_batch=batch, experience={"sources": batch["sources"]})
        if all(experience_directory(path) or (derived_index and path == "SKILL.md") for path in paths):
            update["session_ids"] = sorted({ref["session_id"] for row in batch["sources"] if row["path"] in paths
                                            for ref in row["sources"]})
    return bundle, update
