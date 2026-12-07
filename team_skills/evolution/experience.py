"""Distill optional Markdown from verified user evidence, without editing a Skill."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from team_skills.evolution.experience_admission import experience_user_inputs
from team_skills.evolution.experience_evidence import excerpt, production_receipts, turn_evidence
from team_skills.evolution.methodology import MethodologyOutputError, _ask, _text
from team_skills.evolution.repository import digest
from team_skills.library.experience_index import has_scene_index, sync_experience_index
from team_skills.library.publication_policy import (
    EXPERIENCE_PREFIX,
    canonical_experience_path,
    experience_path,
    experience_review_errors,
    has_experience_entry,
    safe_experience_markdown,
)
from teamEvolver.observability.langfuse import private_trace_content
from teamEvolver.prompts.experience.distillation import AUTO_DISTILL

_FILENAME_INVALID = re.compile(r'[\\/:*?"<>|\x00-\x1f\uFF1A\uFF0F\uFF3C\uFF1F\uFF0A\uFF02\uFF1E\uFF1C\uFF5C]')
_MAX_FILENAME_CHARS = 60
_LEGACY_FILENAME = re.compile(r"(?:note-)?[0-9a-f]{12,64}\.md", re.IGNORECASE)
_EXPERIENCE_LINK = re.compile(rb"(?i)references/experience/")
REQUEST_FRAMING = re.compile(
    r"用户[^。；！？\n]{0,18}?(?:提出|需求|要求|想要|希望|指定|请求|提到|补充|反馈|明示|强调|指明|"
    r"指出|报错|报文字|报乱码|给出|提出异议|否定|纠正|点名|催办|未说明|没有说明)"
    r"|用户(?:若|如|已|曾|先|随后|只)?(?:说|报)"
    r"|(?:用户|客户)(?:的)?(?:原话|诉求|指示)"
    r"|(?:本次|这次|该次|这个|该|真实)(?:互动|会话|案例)(?:中|里|里头)"
    r"|\b(?:when|if|after)\s+(?:the\s+)?(?:user|client)\s+(?:explicitly\s+)?"
    r"(?:asks?|requests?|requires?|mentions?|specifies?|reports?)\b",
    re.IGNORECASE,
)


def normalize_experience_directory(files):
    """Move legacy notes and resolve links without overwriting files."""
    return normalize_experience_paths(files)[0]


def normalize_experience_paths(files):
    bundle, renamed, pending = {}, {}, {}
    case_changed = any(canonical_experience_path(path) != path for path in files)
    for path, data in sorted(files.items()):
        target = canonical_experience_path(path)
        dest = pending if legacy_experience_path(path) else bundle
        if target in dest and dest[target] != data:
            raise ValueError(f"Conflicting experience paths: {target}")
        dest[target] = data
        if path != target:
            renamed[path] = target
    occupied = set(bundle)
    names = {}
    for path, data in pending.items():
        title = experience_title(data.decode("utf-8", errors="replace"))
        if not title:
            raise ValueError(f"Experience needs a Markdown title: {path}")
        directory = path.rsplit("/", 1)[0] + "/"
        same = next((p for p, body in bundle.items()
                     if p.rsplit("/", 1)[0] + "/" == directory and body == data), None)
        dest = same or experience_filename("-".join(title.split()), occupied, directory=directory)
        previous = path.rsplit("/", 1)[-1]
        replacement = dest.rsplit("/", 1)[-1]
        if previous in names and names[previous] != replacement:
            raise ValueError(f"Ambiguous experience link: {previous}")
        names[previous] = replacement
        renamed.update({p: dest for p, target in renamed.items() if target == path})
        renamed[path] = dest
        bundle[dest] = data
    links = re.compile(rb"(?<![A-Za-z0-9_-])(?:"
                       + b"|".join(re.escape(p.encode()) for p in names)
                       + rb")(?![A-Za-z0-9_.-])") if names else None
    for path, data in bundle.items():
        if path.lower().endswith(".md"):
            if case_changed or path == "SKILL.md":
                data = _EXPERIENCE_LINK.sub(EXPERIENCE_PREFIX.encode(), data)
            if links:
                data = links.sub(lambda m: names[m[0].decode()].encode(), data)
            bundle[path] = data
    return bundle, renamed


def legacy_experience_path(path):
    return experience_path(path) and bool(_LEGACY_FILENAME.fullmatch(path.rsplit("/", 1)[-1]))


def experience_title(markdown):
    match = re.match(r"^#[ \t]+(\S[^\r\n]*)", markdown.strip())
    return match[1].strip() if match else ""


def experience_filename(title, used, *, directory=EXPERIENCE_PREFIX):
    """A readable note name, unique inside the bundle and safe as a path segment."""
    base = " ".join(str(title or "").split())
    base = _FILENAME_INVALID.sub("", base).strip(" .")
    base = base[:_MAX_FILENAME_CHARS].rstrip(" .") or "experience"
    name, number = f"{base}.md", 2
    occupied = {canonical_experience_path(path) for path in used}
    while f"{directory}{name}" in occupied:
        name, number = f"{base}-{number}.md", number + 1
    used.add(f"{directory}{name}")
    return f"{directory}{name}"


def _business_order(session):
    value = session.get("business_time")
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            value = None
    if not isinstance(value, datetime):
        value = datetime.min
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc), session["session_id"])


async def distill(llm, *, name, sessions, published, current_ma_prompt=None, checkpoint=None):
    sources = {s["session_id"]: s for s in sorted(sessions, key=_business_order, reverse=True)}
    if not sources:
        return []
    by_session = {sid: experience_user_inputs(s) for sid, s in sources.items()}
    signals = {}
    evidence = []
    for sid, session in sources.items():
        turns = session.get("turns") or []
        for index, turn in enumerate(turns):
            if not isinstance(turn, dict):
                continue
            receipts = production_receipts(turn)
            roles = {row["role"] for row in receipts}
            if not roles.intersection({"implementation", "research"}) and not {"appearance", "verification"} <= roles:
                continue
            key = f"r{len(evidence) + 1}"
            signals[key] = {"session_id": sid, "turn": index + 1}
            evidence.append({"id": key, "turn": index + 1, "case": sid, "kind": "production",
                             **turn_evidence(turn, receipts)})
    covered = {(row["case"], row["turn"]) for row in evidence}
    while any(by_session.values()):
        for sid, items in by_session.items():
            if not items:
                continue
            turn = items.pop()
            if (sid, turn["turn"]) in covered:
                continue
            key = f"s{len(evidence) + 1}"
            signals[key] = {"session_id": sid, "turn": turn["turn"]}
            evidence.append({"id": key, "turn": turn["turn"], "case": sid,
                             "kind": "opening_request" if turn["turn"] == 1 else "followup",
                             "user": turn["text"], "preceding_response": turn["preceding_response"]})
    openings = opening_user_requests(sources.values())
    opening_covered = {ref["session_id"] for ref in signals.values() if ref["turn"] == 1}
    for index, (sid, query) in enumerate(openings.items(), 1):
        if sid not in opening_covered:
            key = f"q{index}"
            signals[key] = {"session_id": sid, "turn": 1}
            evidence.append({"id": key, "case": sid, "turn": 1, "kind": "opening_request", "user": query})
    if not evidence:
        return []
    return await distill_batches(llm, name=name, published=published, sources=sources,
                                 evidence_key="signals", prompt=AUTO_DISTILL, signals=signals,
                                 evidence=evidence,
                                 quotes=[row[k] for row in evidence for k in ("user", "assistant") if k in row],
                                 checkpoint=checkpoint, track_recurrence=True, opening_requests=openings,
                                 current_ma_prompt=current_ma_prompt)


async def distill_batches(llm, *, name, published, sources, evidence_key, prompt, signals, evidence, quotes,
                          checkpoint=None, track_recurrence=False, opening_requests=None, current_ma_prompt=None):
    """Review every input, shrinking slow windows and retaining completed notes on retry."""
    result, known = [], dict(published)

    async def review(batch):
        selected = {row["id"]: signals[row["id"]] for row in batch}
        payload = {**published_context(name, known), evidence_key: batch}
        if current_ma_prompt:
            from team_skills.evolution.source_context import contract_card
            from teamEvolver.prompts.ma.evolution import DISTILLATION_SOURCE_PROMPT_GUIDANCE

            session_ids = dict.fromkeys(item["session_id"] for item in selected.values())
            payload.update(
                ma_prompt_context_guidance=DISTILLATION_SOURCE_PROMPT_GUIDANCE,
                current_ma_skill_prompt=current_ma_prompt,
                historical_session_prompt_contracts=contract_card([sources[sid] for sid in session_ids]),
            )
        openings = opening_requests or {}
        context = {row["id"]: openings[sid] for row in batch
                   if (sid := selected[row["id"]]["session_id"]) in openings
                   and openings[sid] not in (row.get("user"), row.get("quote"))}
        if context:
            payload["opening_requests"] = context

        async def extract():
            with private_trace_content(bool(current_ma_prompt)):
                proposed = await _ask(llm, prompt, payload, "notes", timeout_seconds=100 if len(batch) > 4 else 160)
            return [{k: v for k, v in note.items() if k != "signal_ids"} for note in
                    render_notes(known, sources, selected, proposed, [*quotes, *openings.values()],
                                 track_recurrence=track_recurrence)]

        try:
            if checkpoint is None:
                notes = await extract()
            else:
                key = digest({"prompt": prompt, "input": payload, "sources": selected})
                notes = await checkpoint(key, extract)
        except (TimeoutError, MethodologyOutputError):
            if len(batch) == 1:
                raise
            middle = len(batch) // 2
            await review(batch[:middle])
            await review(batch[middle:])
            return
        known.update({note["path"]: note["markdown"].encode() for note in notes})
        result.extend(notes)

    window, chars = [], 0
    for row in evidence:
        size = len(json.dumps(row, ensure_ascii=False))
        if window and (len(window) >= 16 or chars + size > 25_000):
            await review(window)
            window, chars = [], 0
        window.append(row)
        chars += size
    if window:
        await review(window)
    return result


def opening_user_requests(sessions):
    return {s["session_id"]: excerpt(turns[0]["text"], 650)
            for s in sessions if (turns := experience_user_inputs(s)) and turns[0]["turn"] == 1}


def published_context(name, published):
    notes = {}
    for path, data in sorted(published.items()):
        if not experience_path(path):
            continue
        notes[path] = data.decode("utf-8", errors="replace")[:1200]
    return {
        "skill": name,
        "skill_md": published["SKILL.md"].decode("utf-8", errors="replace")[:36000],
        "existing_notes": notes,
    }


def render_notes(published, sources, signals, proposed, quotes, *, track_recurrence=False):
    result, seen = [], set(published.values())
    by_body = {}
    used = {path for path in published if experience_path(path)}
    long_quotes = {" ".join(quote.split()) for quote in quotes if len(quote.strip()) >= 16}
    long_quotes.discard("")
    for row in proposed:
        ids = row.get("signal_ids")
        if not isinstance(ids, list):
            continue
        keys = list(dict.fromkeys(k for k in ids if isinstance(k, str) and k in signals))
        evidence = [signals[key] for key in keys]
        title, when = (" ".join(_text(row, key).split()) for key in ("title", "when"))
        procedure, check = (_text(row, key, limit=8_000) for key in ("procedure", "check"))
        if not evidence or not all((title, when, procedure, check)):
            continue
        if any(re.search(r"(?m)^[ \t]{0,3}#{1,6}(?:[ \t]|$)", section) for section in (procedure, check)):
            continue
        markdown = f"# {title}\n\n适用情形：{when}\n\n## 做法\n\n{procedure}\n\n## 核验\n\n{check}\n"
        if REQUEST_FRAMING.search(markdown):
            continue
        plain = " ".join(markdown.split())
        if any(quote in plain for quote in long_quotes):
            continue
        if any(sid in markdown for sid in sources if len(sid) >= 8):
            continue
        body = markdown.encode()
        if (not track_recurrence and body in seen) or not safe_experience_markdown(markdown):
            continue
        refs = [{"session_id": s["session_id"], "turn": s["turn"]} for s in evidence]
        if body in by_body:
            previous = by_body[body]["sources"]
            previous.extend(ref for ref in refs if ref not in previous)
            previous_keys = by_body[body]["signal_ids"]
            previous_keys.extend(key for key in keys if key not in previous_keys)
            continue
        path = experience_filename(title, used)
        seen.add(body)
        by_body[body] = {"path": path, "markdown": markdown, "sources": refs, "signal_ids": keys}
        result.append(by_body[body])
    return result


def review_bundle(published, notes, *, max_file_bytes, add_entry=False):
    """Return a reviewable bundle, optionally adding the first reference entry."""
    try:
        bundle = normalize_experience_directory(published)
    except ValueError as exc:
        return None, str(exc)
    if not notes and bundle == published:
        return None, "no_new_experience"
    needs_entry = not has_experience_entry(published)
    if needs_entry and not add_entry:
        return None, "missing_optional_entry"
    occupied = set(bundle) | {canonical_experience_path(note["path"])
                              for note in notes if not legacy_experience_path(note["path"])}
    for note in notes:
        path, body = note["path"], note["markdown"].encode()
        if not experience_path(path) or len(body) > max_file_bytes:
            return None, "invalid_experience"
        path = canonical_experience_path(path)
        if legacy_experience_path(path):
            title = experience_title(note["markdown"])
            if not title:
                return None, "Experience needs a Markdown title to replace its legacy filename"
            path = experience_filename(title, occupied)
        if path not in bundle and body not in bundle.values():
            bundle[path] = body
    if bundle == published:
        return None, "already_covered"
    if notes or needs_entry or has_scene_index(bundle["SKILL.md"]):
        bundle = sync_experience_index(bundle, published)
        if len(bundle["SKILL.md"]) > max_file_bytes:
            return None, "invalid_experience"
    if experience_review_errors(published, bundle):
        return None, "invalid_experience"
    return bundle, "ready_for_review"
