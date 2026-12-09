"""Consolidate one Agent Prompt baseline into a single reviewable publication."""

from .prompt_evolution import apply_prompt_edits
from .schemas import digest

REVIEW_KIND = "ma.prompt_review"
MAX_SYSTEM_BYTES = 128 * 1024


def valid_system(text):
    if not isinstance(text, str) or "\0" in text:
        return False
    try:
        return len(text.encode()) <= MAX_SYSTEM_BYTES
    except UnicodeEncodeError:
        return False


def review_changes(base, proposals):
    """Group by overlapping original text; merge identical edits and their evidence."""
    text = base["system"]
    entries = {}
    for run in proposals:
        result = run["result"]
        for raw in result.get("edits", ()):
            before, after = raw.get("before"), raw.get("after")
            if not isinstance(before, str) or not before.strip() or not isinstance(after, str) or before == after:
                continue
            start = text.find(before)
            if start < 0 or start != text.rfind(before):
                continue
            key = digest([before, after])
            entry = entries.setdefault(key, {
                "id": key, "before": before, "after": after, "reason": raw.get("reason", ""),
                "start": start, "end": start + len(before), "sources": [], "evidence": [],
            })
            source = {"job_id": run["job_id"], "mode": run["mode"], "base_version": result.get("base_version")}
            if source not in entry["sources"]:
                entry["sources"].append(source)
            for quote in raw.get("evidence", ()):
                if quote not in entry["evidence"]:
                    entry["evidence"].append(quote)

    groups = []
    for item in sorted(entries.values(), key=lambda e: (e["start"], e["end"])):
        group = groups[-1] if groups else None
        if not group or item["start"] >= group["end"]:
            group = {"start": item["start"], "end": item["end"], "edits": []}
            groups.append(group)
        group["end"] = max(group["end"], item["end"])
        group["edits"].append(item)
    for group in groups:
        group["first_line"] = text.count("\n", 0, group["start"]) + 1
        group["last_line"] = text.count("\n", 0, group["end"] - 1) + 1
    return groups


def freeze_review(base, groups, selected_ids, manual, reviewed):
    """Match the browser's preview and keep immutable bytes plus change provenance."""
    choices = {item["id"]: item for group in groups for item in group["edits"]}
    if any(key not in choices for key in selected_ids):
        raise ValueError("所选改动已变化，请刷新后再审阅。")
    selected = sorted((choices[key] for key in selected_ids), key=lambda item: item["start"])
    if any(left["end"] > right["start"] for left, right in zip(selected, selected[1:])):
        raise ValueError("所选改动修改了同一段原文，请保留其中一项。")
    draft = base["system"] if manual is None else manual
    try:
        final = apply_prompt_edits(draft, selected)
    except ValueError:
        raise ValueError("手动修改与勾选的建议冲突，请取消该建议或恢复相应原文。") from None
    if final != reviewed:
        raise ValueError("待发布内容与预览不一致，请重新审阅。")
    if not final.strip() or final == base["system"] or not valid_system(final):
        raise ValueError("待发布内容为空、没有改动或超过大小上限。")
    changed_manually = draft != base["system"]
    return {
        "agent_id": base["id"], "base_version": base["version"], "base_sha256": base["sha256"],
        "candidate_sha256": digest(final), "reviewed_system": final, "status": "candidate",
        "content_source": ("te_evolution_and_manual" if selected else "manual") if changed_manually else "te_evolution",
        "edits": selected,
    }
