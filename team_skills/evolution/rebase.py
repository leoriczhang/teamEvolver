"""Carry a pending Candidate's delta onto the current Skill Bundle."""
from difflib import SequenceMatcher

from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.library.bundle import decode_bundle_payload, diff_skill_bundles, encode_bundle_payload
from team_skills.library.repository import SkillLibraryError, SkillLibraryRepository


def same_identity(item, head):
    origin = item["detail"].get("baseline_identity") or {}
    native = (head or {}).get("backend") == "managed-agents"
    return (bool(origin) == native and (not native or all(
        origin.get(key) and origin[key] == head.get(key) for key in ("connection_id", "skill_id")
    )))


def current_baseline(item, head):
    return (not (head or {}).get("deleted") and same_identity(item, head)
            and item["base_version"] == (head or {}).get("version", 0))


def _merge_markdown(base, latest, proposal):
    if any(value is None or len(value) > 128_000 or b"\0" in value for value in (base, latest, proposal)):
        return None
    try:
        lines, online, pending = (value.decode().splitlines(keepends=True) for value in (base, latest, proposal))
    except UnicodeDecodeError:
        return None
    if max(map(len, (lines, online, pending))) > 2_000:
        return None

    def edits(other):
        return [(a, b, tuple(other[c:d]))
                for tag, a, b, c, d in SequenceMatcher(a=lines, b=other).get_opcodes() if tag != "equal"]

    online_edits, pending_edits = edits(online), edits(pending)
    for a, b, replacement in online_edits:
        for c, d, other in pending_edits:
            if (a, b, replacement) == (c, d, other):
                continue
            if max(a, c) < min(b, d) or (a == b and c <= a <= d) or (c == d and a <= c <= b):
                return None
    for a, b, replacement in sorted(set(online_edits + pending_edits), reverse=True):
        lines[a:b] = replacement
    return "".join(lines).encode()


def merge_bundle(base, latest, proposal):
    """Merge independent paths and disjoint Markdown edits."""
    merged = dict(latest)
    conflicts = []
    for path in sorted(base.keys() | proposal.keys()):
        old, live, proposed = base.get(path), latest.get(path), proposal.get(path)
        if proposed == old or live == proposed:
            continue
        if live != old:
            text = _merge_markdown(old, live, proposed) if path.lower().endswith(".md") else None
            if text is None:
                conflicts.append(path)
            else:
                merged[path] = text
        elif proposed is None:
            merged.pop(path, None)
        else:
            merged[path] = proposed
    if conflicts:
        raise CandidateStateError("Latest Skill and Candidate both changed: " + ", ".join(conflicts))
    return merged


async def candidate_on_head(conn, tx, *, item, head, latest=None):
    """Compute the Candidate on the latest Bundle without writing a revision."""
    repo = CandidateRepository(tx)
    if current_baseline(item, head):
        return await repo.read_bundle(conn, item["candidate_id"]), {}
    if not head or head.get("deleted") or not item["base_version"] or not same_identity(item, head):
        raise CandidateStateError("Skill identity changed; the Candidate cannot be merged automatically")
    library = SkillLibraryRepository(tx)
    stored = item["detail"].get("baseline_bundle")
    if head.get("backend") == "managed-agents" and not stored:
        raise CandidateStateError("Cloud Candidate's original Bundle is unavailable")
    try:
        base = (decode_bundle_payload(stored) if stored else await library.read_version_bundle(
            conn, item["skill_name"], item["base_version"], local=True,
        ))
        if latest is None:
            latest = await library.read_version_bundle(conn, item["skill_name"], head["version"])
    except SkillLibraryError as exc:
        raise CandidateStateError("Cannot load both immutable Skill versions for fusion") from exc
    proposed = await repo.read_bundle(conn, item["candidate_id"])
    merged = merge_bundle(base, latest, proposed)
    return merged, {
        "baseline_bundle": encode_bundle_payload(latest),
        "baseline_fusion": {"previous_version": item["base_version"], "version": head["version"],
                            "previous_revision": item["revision"]},
    }


async def rebase_candidate(conn, tx, *, tenant_id, item, head, limits, latest=None):
    """Under the head and Candidate locks, create a revision without carrying any verdict."""
    if current_baseline(item, head):
        return item
    if item["status"] != "open":
        raise CandidateStateError("Candidate validation is still running; retry after it finishes")
    if latest is None and head and not head.get("deleted") and same_identity(item, head):
        latest = await SkillLibraryRepository(tx).read_version_bundle(conn, item["skill_name"], head["version"])
    merged, detail = await candidate_on_head(conn, tx, item=item, head=head, latest=latest)
    if merged == latest:
        raise CandidateStateError("The changes from this Candidate are already in the latest Skill")
    return await CandidateRepository(tx).rebase(
        conn, tenant_id=tenant_id, item=item, bundle=merged, limits=limits, base_version=head["version"],
        detail={**detail, "bundle_diff": diff_skill_bundles(latest, merged),
                "static_validation": {}, "replay_preparation": {}},
    )
