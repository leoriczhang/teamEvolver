"""Maintain the scene index from the Markdown files actually shipped with a Skill."""

import re
from urllib.parse import quote, unquote

from team_skills.library.publication_policy import (
    SCENE_INDEX_HEADING,
    canonical_experience_path,
    experience_path,
    safe_experience_markdown,
)
from teamEvolver.prompts.experience.distillation import INDEX_GUIDANCE, LEGACY_INDEX_POINTER

HEADING = SCENE_INDEX_HEADING
_SECTION = re.compile(rf"(?m)^{re.escape(HEADING)}[ \t]*\n(.*?)(?=^#{{1,2}}[ \t]|\Z)", re.S)
_ENTRY = re.compile(r"(?m)^- \[`[^`\n]+`\]\(<?([^)>\n]+)>?\)[ \t　]+适用场景[：:]\s*(\S[^\n]*)$")
_WHEN = r"适用(?:场景|情形|条件)?|Applicable (?:scenarios?|situations?)|When to use"
_INLINE = re.compile(rf"(?im)^[ \t]*(?:[-*][ \t]+)?\**(?:{_WHEN})\**[ \t]*[：:]\**[ \t]*([^\n]+)")
_SUBSECTION = re.compile(rf"(?im)^#{{2,6}}[ \t]+(?:{_WHEN})[ \t]*[：:]?[ \t]*$")
_NEXT_SECTION = re.compile(r"(?m)^#{1,6}[ \t]|^\s*(?:做法|步骤|核验|Procedure|Check)[：:]")
_UNSAFE_PATH_CHAR = re.compile(r"[\s()<>\[\]`#?%]")


def experience_link_target(path):
    """Keep Unicode filenames readable; escape only Markdown/URL delimiters."""
    return _UNSAFE_PATH_CHAR.sub(lambda item: quote(item[0], safe=""), path)


def _summary(markdown, *, explicit_only=False):
    current = markdown.decode("utf-8", errors="replace")
    if match := _INLINE.search(current):
        text = match[1]
    elif match := _SUBSECTION.search(current):
        text = _NEXT_SECTION.split(current[match.end():].strip(), maxsplit=1)[0]
    elif explicit_only:
        return ""
    else:
        text = next((line for line in current.splitlines()
                     if line.strip() and not line.lstrip().startswith(("#", "<", "```", "|"))), "")
        text = re.split(r"(?<=[。！？])|(?<=[.!?])\s+", text, maxsplit=1)[0]
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = "；".join(
        line.strip().removeprefix("- ").removeprefix("* ").strip()
        for line in text.splitlines() if line.strip()
    )
    text = " ".join(text.replace("**", "").split())
    if not text or not safe_experience_markdown(text):
        return ""
    return text if len(text) <= 250 else text[:249].rstrip() + "…"


def _rows(entry):
    return {canonical_experience_path(unquote(match[1])): match[2].strip()
            for section in _SECTION.finditer(entry) for match in _ENTRY.finditer(section[1])}


def has_scene_index(entry):
    return bool(_SECTION.search(entry.decode("utf-8", errors="replace")))


def sync_experience_index(bundle, baseline):
    """Keep curated scene text when a note's applicability has not changed."""
    entry = bundle["SKILL.md"].decode("utf-8", errors="replace")
    prior_entry = baseline.get("SKILL.md", b"").decode("utf-8", errors="replace")
    prior_rows = _rows(prior_entry)
    current_rows = _rows(entry)
    notes = {path: body for path, body in bundle.items() if experience_path(path)}
    before = {canonical_experience_path(path): body for path, body in baseline.items() if experience_path(path)}
    if not notes and not (_SECTION.search(entry) or prior_rows):
        return bundle
    base = _SECTION.sub("", entry).strip("\n")
    if not _SECTION.search(entry) and base.endswith(LEGACY_INDEX_POINTER):
        base = base[:-len(LEGACY_INDEX_POINTER)].rstrip("\n")
    lines = []
    for path in dict.fromkeys([*prior_rows, *current_rows, *sorted(notes)]):
        if path not in notes:
            continue
        scene = _summary(notes[path])
        old_scene = prior_rows.get(path) or current_rows.get(path)
        if old_scene:
            explicit = _summary(notes[path], explicit_only=True)
            if not explicit or explicit == _summary(before.get(path, b""), explicit_only=True):
                scene = old_scene
        if not scene:
            scene = f"与「{path.rsplit('/', 1)[-1][:-3]}」对应的任务。"
        target = experience_link_target(path)
        lines.append(f"- [`{target}`]({target})　适用场景：{scene}")
    footer = f"\n\n{HEADING}\n\n{INDEX_GUIDANCE}\n\n" + "\n".join(lines) if lines else ""
    return {**bundle, "SKILL.md": (base.rstrip("\n") + footer + "\n").encode()}
