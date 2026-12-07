"""Small revision-specific projections of the recorded Skill Bundle diff."""

from __future__ import annotations

import json

from team_skills.library.publication_policy import canonical_experience_path, experience_path


def prompt_changes(detail: dict, *, tree_sha256: str) -> dict | None:
    diff = detail.get("bundle_diff") or {}
    files = diff.get("files")
    if not tree_sha256 or diff.get("after_tree_sha256") != tree_sha256 or not isinstance(files, list):
        return None
    changes = [f for f in files if isinstance(f, dict) and f.get("path") and f.get("status") in {
        "added", "modified", "deleted",
    }]
    reasons = {
        f["path"]: str(f.get("reason") or "")[:400]
        for f in (detail.get("file_changes") or [])
        if isinstance(f, dict) and f.get("path")
    }
    changes.sort(key=lambda f: (f["path"] != "SKILL.md", f["path"]))
    projected = []
    for f in changes[:20]:
        excerpt = []
        for line in (f.get("diff") or "")[:24000].splitlines()[2:]:
            if line.startswith(("+", "-")) and line[1:].strip():
                excerpt.append(line[:300])
            if len(excerpt) == 8:
                break
        projected.append({
            "path": f["path"], "status": f["status"], "reason": reasons.get(f["path"], ""),
            "excerpt": excerpt,
        })
    return {
        "before_tree_sha256": diff.get("before_tree_sha256"),
        "after_tree_sha256": tree_sha256,
        "rationale": str(detail.get("rationale") or "")[:1000],
        "edit_summary": _summary(detail.get("edit_summary")),
        "files": projected,
        "file_count": len(changes),
        "brief_evidence": _brief_evidence(changes),
    }


def _brief_evidence(changes):
    """Keep the complete new-note inventory independently of the diff preview limit."""
    removed = [f for f in changes if f["status"] == "deleted" and experience_path(f["path"])]
    removed_paths = {canonical_experience_path(f["path"]) for f in removed}
    removed_hashes = {f["old_sha256"] for f in removed if f.get("old_sha256")}
    notes = [
        {"path": f["path"], "sha256": f.get("new_sha256")}
        for f in changes if f["status"] == "added" and experience_path(f["path"])
        and canonical_experience_path(f["path"]) not in removed_paths
        and f.get("new_sha256") not in removed_hashes
    ]
    skill_files = []
    for f in (f for f in changes if not experience_path(f["path"])):
        if len(skill_files) == 10:
            break
        diff = f.get("diff") or ""
        if diff:
            limit = 7200 if f["path"] == "SKILL.md" else 1800
            if len(diff) > limit:
                diff = diff[:limit * 2 // 3] + "\n[…]\n" + diff[-limit // 3:]
            skill_files.append({"path": f["path"], "status": f["status"], "evidence": diff})
    return {"skill_files": skill_files, "added_experiences": notes}


def revision_evidence(detail, *, base_version, tree_sha256):
    detail = detail or {}
    changes = prompt_changes(detail, tree_sha256=tree_sha256)
    return {
        "base_version": base_version,
        "prompt_changes": changes,
        "report_source_ids": detail.get("session_ids") or [],
    }


def _summary(value) -> str:
    if not value:
        return ""
    return (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))[:1200]
