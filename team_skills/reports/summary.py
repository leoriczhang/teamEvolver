"""Generate the Skill and experience briefs for the daily report."""

import json
from collections import Counter

from openai import APIError

from team_skills.evolution.agent.contract import extract_json_object
from team_skills.library.publication_policy import canonical_experience_path, experience_path
from teamEvolver.prompts.skills.daily_report import BRIEF_RETRY, EXPERIENCE_BRIEF, SKILL_BRIEF

ACTIONS = {"added", "modified", "deleted"}
SKILL_CHANGES_PER_OUTPUT = 2
EXPERIENCE_EXAMPLES_PER_OUTPUT = 1


def _event_key(item):
    return f"{item['candidate_id']}:{item['seq']}"


def brief_inputs(events):
    skill_files, notes = [], {}
    incomplete = False
    for item in events:
        changes = item["prompt_changes"]
        if changes is None:
            incomplete = True
            continue
        scope = {"event_key": _event_key(item), "skill": item["skill_name"], "revision": item["revision"]}
        evidence = changes.get("brief_evidence")
        if evidence is None:
            files = changes["files"]
            incomplete |= len(files) < changes["file_count"]
            evidence = {"skill_files": [], "added_experiences": []}
            for file in files:
                path, status, excerpt = (file[key] for key in ("path", "status", "excerpt"))
                if not experience_path(path):
                    if excerpt:
                        evidence["skill_files"].append({"path": path, "status": status, "evidence": "\n".join(excerpt)})
                elif status == "added":
                    body = "\n".join(line[1:] for line in excerpt if line.startswith("+"))
                    evidence["added_experiences"].append({"path": path, "excerpt": body})
        skill_files.extend({**scope, **file} for file in evidence["skill_files"])
        for note in evidence["added_experiences"]:
            key = (scope["event_key"], canonical_experience_path(note["path"]))
            notes.setdefault(key, {**scope, **note})
    return skill_files, list(notes.values()), incomplete


def _text(value, limit, *, nullable=False):
    if nullable and value is None:
        return None
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
        raise ValueError("invalid daily brief text")
    return " ".join(value.split())


def _validate(raw, kind, references):
    rows = json.loads(extract_json_object(raw) or "{}").get(kind)
    if not isinstance(rows, list):
        raise ValueError("missing daily brief rows")
    output, seen, counts = [], set(), Counter()
    for row in rows:
        ref = row["reference"]
        if type(ref) is not int or ref not in references:
            raise ValueError("unknown daily brief reference")
        source = references[ref]
        if kind == "experiences":
            if ref in seen:
                raise ValueError("duplicate experience reference")
            seen.add(ref)
            output.append((ref, _text(row["text"], 220, nullable=True)))
        else:
            action, text = row["action"], _text(row["text"], 120)
            if action not in ACTIONS or source["status"] not in {"modified", action}:
                raise ValueError("daily brief action disagrees with file status")
            event = source["event_key"]
            counts[event] += 1
            if counts[event] > SKILL_CHANGES_PER_OUTPUT or (event, text) in seen:
                raise ValueError("too many or repeated Skill changes in one revision")
            seen.add((event, text))
            output.append({"event_key": event, "skill": source["skill"], "path": source["path"],
                           "action": action, "text": text})
    if kind == "experiences" and seen != references.keys():
        raise ValueError("missing experience reference")
    return output


async def _ask(llm, prompt, kind, references, *, omit=()):
    data = [{"reference": ref, **{k: v for k, v in row.items() if k not in omit}} for ref, row in references.items()]
    messages = [{"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)}]
    for attempt in range(2):
        raw = await llm.chat(
            messages, response_format={"type": "json_object"}, max_tokens=4096,
            trace_name=f"skill.evolution.daily_brief.{kind}",
        )
        try:
            return _validate(raw, kind, references)
        except (ValueError, TypeError, AttributeError, KeyError):
            if attempt:
                raise ValueError("invalid daily brief model output") from None
            messages.append({"role": "user", "content": BRIEF_RETRY})


def _skill_batches(files):
    """Keep each revision together and bound the amount of diff text per request."""
    batch, size, start = {}, 0, 0
    while start < len(files):
        end = start + 1
        while end < len(files) and files[end]["event_key"] == files[start]["event_key"]:
            end += 1
        cost = sum(len(row["evidence"]) for row in files[start:end])
        if batch and size + cost > 26000:
            yield batch
            batch, size = {}, 0
        batch.update(enumerate(files[start:end], start + 1))
        size += cost
        start = end
    if batch:
        yield batch


async def summarize_brief(llm, files, notes, read_bodies):
    changes, experiences, unavailable = [], [], []
    try:
        for batch in _skill_batches(files):
            changes.extend(await _ask(llm, SKILL_BRIEF, "changes", batch))
    except (APIError, TimeoutError, RuntimeError, ValueError):
        unavailable.append("changes")
    examples, texts, counts = {}, {}, Counter()
    for ref, note in enumerate(notes, 1):
        key = note["event_key"]
        if counts[key] < EXPERIENCE_EXAMPLES_PER_OUTPUT and (note.get("sha256") or note.get("excerpt")):
            counts[key] += 1
            examples[ref] = note
    for offset in range(0, len(examples), 8):
        batch = dict(list(examples.items())[offset:offset + 8])
        if "experiences" not in unavailable:
            hashes = sorted({note["sha256"] for note in batch.values() if note.get("sha256")})
            bodies = await read_bodies(hashes) if hashes else {}
            referenced = {
                ref: {**note, "body": body} for ref, note in batch.items()
                if (body := (bodies.get(note.get("sha256")) or note.get("excerpt") or "").strip())
            }
            try:
                if referenced:
                    texts.update(await _ask(llm, EXPERIENCE_BRIEF, "experiences", referenced,
                                            omit=("sha256", "excerpt", "event_key")))
            except (APIError, TimeoutError, RuntimeError, ValueError):
                unavailable.append("experiences")
    experiences.extend(
        {**{key: note[key] for key in ("path", "skill", "event_key")}, "text": texts.get(ref)}
        for ref, note in enumerate(notes, 1)
    )
    return {"changes": changes, "experiences": experiences, "unavailable": unavailable}
