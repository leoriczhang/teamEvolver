"""Semantic checks for experience ownership and supporting evidence."""

from openai import APIError

from team_skills.evolution.methodology import MethodologyOutputError, _ask
from teamEvolver.prompts.experience.maintenance import SCOPE_RETRY


async def _review(llm, prompt, payload):
    try:
        return await _ask(llm, prompt, payload, "checks", timeout_seconds=100)
    except (APIError, RuntimeError) as exc:
        raise MethodologyOutputError("Experience review model is temporarily unavailable") from exc


def _validated_checks(rows, ids, skill_md):
    seen, by_id, missing_citations = set(), {}, set()
    for row in rows:
        key, scope, basis = (row.get(k) for k in ("id", "scope", "basis"))
        if (not isinstance(key, str) or key not in ids or key in seen
                or scope not in ("owned", "outside", "unclear")):
            raise MethodologyOutputError("Invalid experience scope review")
        seen.add(key)
        if scope == "owned" and (not isinstance(basis, str) or not basis.strip() or basis.strip() not in skill_md):
            missing_citations.add(key)
        else:
            by_id[key] = row
    if seen != ids:
        raise MethodologyOutputError("Incomplete experience scope review")
    return by_id, missing_citations


async def experience_checks(llm, prompt, payload):
    ids = {note["id"] for note in payload["notes"]}
    skill_md = payload["skill_md"]
    rows = await _review(llm, prompt, payload)
    by_id, unresolved = _validated_checks(rows, ids, skill_md)
    if not unresolved:
        return by_id

    retry_prompt = prompt + SCOPE_RETRY
    retry_notes = [note for note in payload["notes"] if note["id"] in unresolved]
    retry_payload = {**payload, "notes": retry_notes}
    if "evidence" in payload:
        cited = {key for note in retry_notes for key in note["signal_ids"]}
        retry_payload["evidence"] = {k: v for k, v in payload["evidence"].items() if k in cited}
    try:
        rows = await _review(llm, retry_prompt, retry_payload)
        corrected, unresolved = _validated_checks(rows, unresolved, skill_md)
        by_id.update(corrected)
    except (MethodologyOutputError, TimeoutError):
        if not by_id:
            raise
    # An unverified ownership claim cannot stage an experience. Keep the
    # verdicts that already passed while rejecting only unresolved items.
    for key in unresolved:
        by_id[key] = {"id": key, "scope": "unclear", "basis": "", "evidence": "unsupported", "quality": "thin"}
    return by_id
