"""Resolve incoming experience against the effective Skill bundle."""

from openai import APIError

from team_skills.evolution.experience import (
    REQUEST_FRAMING,
    experience_filename,
    experience_title,
)
from team_skills.evolution.experience_scope import experience_checks
from team_skills.evolution.methodology import MethodologyOutputError, _ask
from team_skills.evolution.repository import digest
from team_skills.library.publication_policy import experience_path, safe_experience_markdown
from teamEvolver.prompts.experience.maintenance import CONSOLIDATE, CONSOLIDATE_RETRY, REVIEW_UPDATE


def _combine(notes, **fields):
    return {
        **notes[0], **fields,
        "inputs": list(dict.fromkeys(
            key for note in notes for key in (note.get("inputs") or [digest(note["markdown"].strip())])
        )),
        "sources": [ref for note in notes for ref in note["sources"]],
    }


async def consolidate(llm, *, name, target, notes, published=None):
    """Return validated add/extend/covered operations, with original evidence."""
    existing = {path: body.decode("utf-8") for path, body in sorted(target.items()) if experience_path(path)}
    known = {body.strip(): path for path, body in existing.items()}
    duplicate, pending = {}, {}
    for note in notes:
        body = note["markdown"].strip()
        if body in known:
            duplicate.setdefault(known[body], []).append(note)
        else:
            pending.setdefault(body, []).append(note)
    results = [_combine(group, path=path, action="covered") for path, group in duplicate.items()]
    incoming = [_combine(group) for group in pending.values()]
    skill_md = (target if published is None else published).get("SKILL.md", b"").decode("utf-8")
    for start in range(0, len(incoming), 12):
        window = incoming[start:start + 12]
        if not existing and len(window) == 1:
            op = window[0]
            op = {**op, "action": "create",
                  "path": experience_filename(experience_title(op["markdown"]), set(target))}
            results.extend(await _review_updates(llm, [op], existing, {"n1": op},
                                                 [{"incoming": ["n1"]}], skill_md))
            break
        old = {f"e{i}": path for i, path in enumerate(existing, 1)}
        new = {f"n{i}": note for i, note in enumerate(window, 1)}
        payload = {"skill": name, "existing": {i: existing[p] for i, p in old.items()},
                   "incoming": {i: n["markdown"] for i, n in new.items()}}
        if sum(len(v.encode()) for k in ("existing", "incoming") for v in payload[k].values()) > 200_000:
            raise MethodologyOutputError("Experience inventory is too large for one consolidation request")
        for correction in ("", CONSOLIDATE_RETRY):
            try:
                groups = await _ask(llm, CONSOLIDATE + correction, payload, "groups", timeout_seconds=100)
                parsed = _parse(groups, old, new, existing=existing)
                parsed = await _review_updates(llm, parsed, existing, new, groups, skill_md)
                break
            except MethodologyOutputError:
                if correction:
                    raise
            except (APIError, RuntimeError) as exc:
                raise MethodologyOutputError("Experience consolidation model is temporarily unavailable") from exc
        for op in parsed:
            if op["action"] == "update":
                existing[op["path"]] = op["markdown"]
            elif op["action"] == "extend":
                path = op["path"]
                existing[path] = f"{existing[path].rstrip()}\n\n{op['markdown'].strip()}\n"
            elif op["action"] == "create":
                # Resolve paths here so the next window can extend these same files.
                op["path"] = experience_filename(experience_title(op["markdown"]), set(target) | set(existing))
                existing[op["path"]] = op["markdown"]
        results.extend(parsed)
    return results


async def _review_updates(llm, operations, existing, incoming, groups, skill_md):
    notes, accepted = [], []
    for op, group in zip(operations, groups, strict=True):
        action = op["action"]
        original = existing.get(op.get("path"), "") if action != "create" else ""
        merged = f"{original.rstrip()}\n\n{op['markdown'].strip()}\n" if action == "extend" else op["markdown"]
        if action == "covered":
            merged = original
        notes.append((op, {"id": str(len(notes) + 1), "action": action, "original": original,
                           "incoming": [incoming[i]["markdown"] for i in group["incoming"]], "merged": merged}))
    if not notes:
        return accepted
    reviewed = await experience_checks(llm, REVIEW_UPDATE, {
        "skill_md": skill_md, "notes": [note for _, note in notes],
    })
    for op, note in notes:
        review = reviewed[note["id"]]
        if op["action"] == "covered" and (review["scope"] != "owned" or review.get("issues") != []):
            raise MethodologyOutputError("Existing experience did not cover the new method")
        if review["scope"] != "owned":
            continue
        if review.get("issues") != []:
            raise MethodologyOutputError("Consolidated update did not preserve the original experience")
        accepted.append(op)
    return accepted


def _parse(groups, old, new, *, existing=None):
    consumed, extended, out = set(), set(), []
    for group in groups:
        action, ids, dest = (group.get(k) for k in ("action", "incoming", "existing"))
        if (action not in ("covered", "extend", "create") or not isinstance(ids, list) or not ids
                or any(not isinstance(i, str) or i not in new for i in ids)
                or len(set(ids)) != len(ids) or consumed.intersection(ids)):
            raise MethodologyOutputError("Invalid experience consolidation group")
        consumed.update(ids)
        if action == "create":
            if dest not in (None, ""):
                raise MethodologyOutputError("New experience cannot replace an existing path")
            dest = None
        elif not isinstance(dest, str) or dest not in old or (action == "extend" and dest in extended):
            raise MethodologyOutputError("Unknown or repeated experience consolidation target")
        elif action == "extend":
            extended.add(dest)
        note = _combine([new[i] for i in ids], action=action)
        if dest is not None:
            note["path"] = old[dest]
        if action == "extend" or (action == "create" and len(ids) > 1):
            body = group.get("markdown")
            original_title = experience_title(existing[note["path"]]) if existing and action == "extend" else ""
            if (not isinstance(body, str) or not safe_experience_markdown(body) or REQUEST_FRAMING.search(body)
                    or any(ref["session_id"] in body for ref in note["sources"] if len(ref["session_id"]) >= 8)
                    or (action == "create" and not experience_title(body))
                    or (action == "extend" and not original_title
                        and any(line.startswith("# ") for line in body.splitlines()))):
                raise MethodologyOutputError("Invalid experience consolidation Markdown")
            if original_title:
                if (experience_title(body) != original_title or sum(
                    line.startswith("# ") for line in body.splitlines()
                ) != 1):
                    raise MethodologyOutputError("Updated experience must keep the original title")
                note["action"] = "update"
                note["inputs"] = list(dict.fromkeys([
                    *note["inputs"], digest(existing[note["path"]].strip()),
                ]))
            note["markdown"] = body.strip() + "\n"
        if action == "create" and not experience_title(note["markdown"]):
            raise MethodologyOutputError("New experience needs a Markdown title")
        out.append(note)
    if consumed != new.keys():
        raise MethodologyOutputError("Experience consolidation omitted incoming notes")
    return out
