"""Resolve business change groups against the exact bytes of two Skill Bundles."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher

from team_skills.library.bundle import bundle_tree_sha256, diff_skill_bundles
from team_skills.library.experience_index import experience_link_target, sync_experience_index
from team_skills.library.publication_policy import changed_paths, experience_path

MAX_GROUPS = 32
MAX_PARTS = 256


@dataclass(frozen=True)
class Part:
    path: str
    start: int | None
    end: int | None
    old: bytes | None
    new: bytes | None

    @property
    def key(self):
        return (self.path, self.start, self.end, hashlib.sha256(self.new or b"").hexdigest())


def parts_for(baseline, bundle):
    by_path = {}
    for path in sorted(changed_paths(baseline, bundle)):
        old, new = baseline.get(path), bundle.get(path)
        whole = [Part(path, None, None, old, new)]
        # Keep executable files, reference notes and non-text files indivisible.
        if path != "SKILL.md" or old is None or new is None or max(len(old), len(new)) > 128_000:
            by_path[path] = whole
            continue
        before, after = old.splitlines(keepends=True), new.splitlines(keepends=True)
        if max(len(before), len(after)) > 2_000:
            by_path[path] = whole
            continue
        by_path[path] = [
            Part(path, a, b, b"".join(before[a:b]), b"".join(after[c:d]))
            for tag, a, b, c, d in SequenceMatcher(a=before, b=after).get_opcodes() if tag != "equal"
        ]
    return by_path


def compile_groups(baseline, bundle, declarations):
    """Accept only a complete, disjoint partition of the Candidate's changes."""
    if not baseline or not isinstance(declarations, list) or not 1 <= len(declarations) <= MAX_GROUPS:
        return {}
    by_path = parts_for(baseline, bundle)
    expected = {part.key for parts in by_path.values() for part in parts}
    if not expected or len(expected) > MAX_PARTS:
        return {}
    used, groups = set(), []
    for index, declaration in enumerate(declarations, 1):
        if not isinstance(declaration, dict):
            return {}
        title, reason, selectors = (declaration.get(key) for key in ("title", "reason", "changes"))
        if (not isinstance(title, str) or not title.strip() or len(title) > 120
                or not isinstance(reason, str) or len(reason) > 800
                or not isinstance(selectors, list) or not 1 <= len(selectors) <= MAX_PARTS):
            return {}
        members = []
        for selector in selectors:
            if not isinstance(selector, dict) or not isinstance(path := selector.get("path"), str):
                return {}
            matched = by_path.get(path, [])
            if "excerpt" in selector:
                excerpt = selector["excerpt"]
                if path != "SKILL.md" or not isinstance(excerpt, str) or not excerpt.strip() or len(excerpt) > 1000:
                    return {}
                # Compare text lines without folding the stored patch bytes.
                needle = excerpt.strip().encode("utf-8", errors="replace")
                matched = [part for part in matched if any(
                    needle in (value or b"").replace(b"\r\n", b"\n") for value in (part.old, part.new)
                )]
                if len(matched) != 1:
                    return {}
            if not matched or any(part.key in used for part in matched):
                return {}
            used.update(part.key for part in matched)
            members.extend(matched)
        groups.append({
            "id": f"change-{index}", "title": title.strip(), "reason": reason.strip(),
            "paths": sorted({part.path for part in members}), "parts": [list(part.key) for part in members],
        })
    if used != expected:
        return {}
    # The model declares semantic dependencies. Independently reject a split
    # that would separate an explicit path reference from its changed file.
    owners = {tuple(key): group["id"] for group in groups for key in group["parts"]}
    for part in by_path.get("SKILL.md", []):
        for path, related in by_path.items():
            if path != part.path and owners[part.key] != owners[related[0].key] and any(
                path.encode() in (text or b"") for text in (part.old, part.new)
            ):
                return {}
    return manifest_for(baseline, bundle, groups)


def manifest_for(baseline, bundle, groups, *, derived_index=False):
    return {"baseline": bundle_tree_sha256(baseline), "candidate": bundle_tree_sha256(bundle),
            "groups": groups, "derived_index": derived_index}


def resolve_groups(baseline, bundle, manifest):
    if (not manifest or manifest["candidate"] != bundle_tree_sha256(bundle)
            or manifest["baseline"] != bundle_tree_sha256(baseline)):
        return [], {}
    content = {**bundle, "SKILL.md": baseline["SKILL.md"]} if manifest.get("derived_index") else bundle
    parts = {part.key: part for entries in parts_for(baseline, content).values() for part in entries}
    groups = manifest["groups"]
    keys = [tuple(key) for group in groups for key in group["parts"]]
    if len(keys) != len(parts) or set(keys) != parts.keys():
        return [], {}
    return groups, parts


def recompose(baseline, groups, parts, *, derived_index=False):
    selected = defaultdict(list)
    for group in groups:
        for key in group["parts"]:
            part = parts[tuple(key)]
            selected[part.path].append(part)
    bundle = dict(baseline)
    for path, patches in selected.items():
        if patches[0].start is None:
            if patches[0].new is None:
                bundle.pop(path)
            else:
                bundle[path] = patches[0].new
        else:
            lines = baseline[path].splitlines(keepends=True)
            for patch in sorted(patches, key=lambda part: part.start, reverse=True):
                lines[patch.start:patch.end] = [patch.new]
            bundle[path] = b"".join(lines)
    return sync_experience_index(bundle, baseline) if derived_index else bundle


def projected_groups(groups):
    return [{key: group[key] for key in ("id", "title", "reason", "paths")} for group in groups]


def review_groups(baseline, bundle, manifest):
    groups, parts = resolve_groups(baseline, bundle, manifest)
    if len(groups) < 2:
        return []
    review = []
    derived_index = bool(manifest.get("derived_index"))
    for group, summary in zip(groups, projected_groups(groups), strict=True):
        paths = summary["paths"]
        after = recompose(baseline, [group], parts, derived_index=derived_index)
        before = {path: baseline[path] for path in paths if path in baseline}
        after = {path: after[path] for path in paths if path in after}
        review.append({**summary, "diff": diff_skill_bundles(before, after)})
    return review


def experience_addition_groups(baseline, bundle, titles):
    """A standalone new note is a business change; consolidation stays coupled."""
    if "SKILL.md" not in baseline:
        return {}
    content = {**bundle, "SKILL.md": baseline["SKILL.md"]}
    paths = changed_paths(baseline, content)
    if (not 2 <= len(paths) <= MAX_GROUPS or not all(map(experience_path, paths))
            or any(path in baseline or path not in titles for path in paths)):
        return {}
    derived_index = content != bundle
    if derived_index and sync_experience_index(content, baseline) != bundle:
        return {}
    # A sibling filename mentioned in a note can indicate a dependency.
    names = {path: path.rsplit("/", 1)[-1].lower() for path in paths}
    for path in paths:
        note = bundle[path].lower()
        if any(other != path and any(
            value.encode() in note for value in (name, experience_link_target(name).lower())
        ) for other, name in names.items()):
            return {}
    manifest = compile_groups(baseline, content, [
        {"title": titles[path], "reason": "引用了原始会话的参考经验", "changes": [{"path": path}]}
        for path in sorted(paths)
    ])
    if not manifest or not derived_index:
        return manifest
    groups = [{**group, "paths": ["SKILL.md", *group["paths"]]} for group in manifest["groups"]]
    return manifest_for(baseline, bundle, groups, derived_index=True)
