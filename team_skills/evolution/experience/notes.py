"""Name and normalize reference notes, and check the resulting Skill bundle."""

import asyncio
import re

from team_skills.evolution.methodology import MethodologyOutputError, _ask
from team_skills.library.experience_index import has_scene_index, sync_experience_index
from team_skills.library.publication_policy import (
    EXPERIENCE_PREFIX,
    canonical_experience_path,
    experience_path,
    experience_review_errors,
    has_experience_entry,
    safe_experience_markdown,
)
from teamEvolver.prompts.experience.maintenance import REWRITE

_FILENAME_INVALID = re.compile(r'[\\/:*?"<>|\x00-\x1f\uFF1A\uFF0F\uFF3C\uFF0A\uFF02\uFF1C\uFF1E\uFF5C]')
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


async def rewrite_experience(llm, notes, *, concurrency=8):
    """Batch unique inputs, retry rejected rows individually, and report failures."""
    inputs = dict(enumerate(sorted(set(notes))))
    gate = asyncio.Semaphore(concurrency)
    output, rejected = {}, {}

    async def review(ids, retry=True):
        try:
            async with gate:
                rows = await _ask(
                    llm, REWRITE, {"notes": [{"id": str(i), "markdown": inputs[i]} for i in ids]},
                    "notes", timeout_seconds=90,
                )
        except (TimeoutError, MethodologyOutputError, RuntimeError) as exc:
            rows = []
            reason = type(exc).__name__
        else:
            reason = "model output failed style or content checks"
        by_id = {}
        for row in rows:
            key = str(row.get("id"))
            by_id.setdefault(key, []).append(row.get("markdown"))
        missing = []
        for i in ids:
            values = by_id.get(str(i), [])
            body = values[0] if len(values) == 1 and isinstance(values[0], str) else ""
            if (experience_title(body) and not REQUEST_FRAMING.search(body)
                    and safe_experience_markdown(body) and len(body) >= len(inputs[i]) * 0.6
                    and body.count("\n") >= 2):
                output[inputs[i]] = body.strip() + "\n"
            else:
                missing.append(i)
        if missing and retry:
            await asyncio.gather(*(review([i], retry=False) for i in missing))
        else:
            rejected.update({inputs[i]: reason for i in missing})

    ids = list(inputs)
    await asyncio.gather(*(review(ids[start:start + 5]) for start in range(0, len(ids), 5)))
    return output, rejected
