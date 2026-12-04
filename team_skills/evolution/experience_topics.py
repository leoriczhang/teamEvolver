"""Compose a Skill's related experience into one file per Topic."""
from __future__ import annotations

import asyncio
import logging
import re
from urllib.parse import unquote

from openai import APIError

from team_skills.evolution.experience import REQUEST_FRAMING, experience_filename
from team_skills.evolution.methodology import MethodologyOutputError, _ask
from team_skills.library.experience_index import sync_experience_index
from team_skills.library.publication_policy import (
    experience_path,
    experience_review_errors,
    safe_experience_markdown,
)
from teamEvolver.prompts.experience.maintenance import COMPOSE_TOPIC, MERGE_EXPERIENCE_TOPICS

_MAX_NOTES = 40
_MAX_BYTES = 64_000
_HEADINGS = re.compile(r"(?m)^(#{1,6})[ \t]+(.+)$")
_GENERIC = {"适用情形", "适用场景", "做法", "核验", "when to use", "procedure", "verification"}
_SCENE = re.compile(r"(?im)^(?:适用场景[：:]|Applicable scenarios:)\s*\S")
logger = logging.getLogger(__name__)


async def merge_experience_topics(llm, *, name, bundle):
    """Model calls operate on immutable bundle bytes, outside the write transaction."""
    files = {p: body for p, body in sorted(bundle.items()) if experience_path(p)}
    if not 2 <= len(files) <= _MAX_NOTES or sum(map(len, files.values())) > _MAX_BYTES:
        return []
    paths = {f"n{i}": path for i, path in enumerate(files, 1)}
    try:
        payload = {
            "skill": name,
            "skill_md": bundle["SKILL.md"].decode()[:8000],
            "notes": {i: {"path": p, "markdown": files[p].decode()} for i, p in paths.items()},
        }
    except UnicodeDecodeError as exc:
        raise MethodologyOutputError("Topic input was not valid UTF-8") from exc
    groups = await _ask(llm, MERGE_EXPERIENCE_TOPICS, payload, "topics", timeout_seconds=130)
    plans, seen = [], set()
    for group in groups:
        ids, title = group.get("ids"), group.get("title")
        if (not isinstance(ids, list) or len(ids) < 2
                or any(not isinstance(i, str) or i not in paths for i in ids)
                or len(set(ids)) != len(ids) or seen.intersection(ids)
                or not isinstance(title, str) or not title.strip()):
            raise MethodologyOutputError("Topic named an unknown input")
        seen.update(ids)
        plans.append((title.strip(), ids))
    gate = asyncio.Semaphore(4)

    async def compose(title, ids):
        async with gate:
            result = await _ask(llm, COMPOSE_TOPIC, {
                "topic": title, "inputs": {i: payload["notes"][i]["markdown"] for i in ids},
            }, "notes", timeout_seconds=100, max_tokens=16384)
        coverage = result[0].get("coverage") if len(result) == 1 else None
        body = result[0].get("markdown") if len(result) == 1 else None
        headings = {heading for _, heading in _HEADINGS.findall(body)} if isinstance(body, str) else set()
        if (not isinstance(coverage, list) or len(coverage) != len(ids)
                or any(not isinstance(row, dict) or row.get("id") not in ids
                       or not isinstance(row.get("section"), str)
                       or row.get("section") not in headings or not str(row.get("retained") or "").strip()
                       for row in coverage)
                or {row["id"] for row in coverage} != set(ids)):
            raise MethodologyOutputError("Topic did not account for each original experience")
        return {"paths": [paths[i] for i in ids], "title": title, "markdown": body}

    results = await asyncio.gather(*(compose(title, ids) for title, ids in plans), return_exceptions=True)
    completed = []
    for result in results:
        if isinstance(result, (APIError, RuntimeError, TimeoutError, ValueError)):
            logger.warning("Retaining original Topic inputs for %s (%s)", name, type(result).__name__)
            continue
        if isinstance(result, BaseException):
            raise result
        completed.append(result)
    return completed


def apply_experience_topics(bundle, groups, limits):
    """Validate the full plan before replacing any experience file."""
    result, aliases, seen, titles = dict(bundle), {}, set(), set()
    for group in groups:
        paths, title, body = group.get("paths"), group.get("title"), group.get("markdown")
        if (not isinstance(paths, list) or len(paths) < 2
                or any(not isinstance(p, str) or p not in bundle or not experience_path(p) for p in paths)
                or len(set(paths)) != len(paths) or seen.intersection(paths)):
            raise MethodologyOutputError("Topic paths must be distinct existing experience files")
        if not isinstance(title, str) or not title.strip() or not isinstance(body, str):
            raise MethodologyOutputError("Missing Topic title or Markdown")
        title, body = title.strip(), body.strip()
        headings = _HEADINGS.findall(body)
        names = [h.strip().rstrip("：:").casefold() for _, h in headings]
        if (not body.startswith(f"# {title}\n") or [h for level, h in headings if level == "#"] != [title]
                or len(headings) < 2 or len(set(names)) != len(names) or set(names[1:]) & _GENERIC
                or not _SCENE.search(body.split("\n## ", 1)[0]) or title.casefold() in titles
                or not safe_experience_markdown(body) or REQUEST_FRAMING.search(body)
                or len(body.encode()) + 1 > limits.max_file_bytes):
            raise MethodologyOutputError("Topic Markdown is invalid or has repeated headings")
        titles.add(title.casefold())
        seen.update(paths)
        default = experience_filename(title, set())
        if default in bundle and default not in paths:
            raise MethodologyOutputError("Include the existing Topic when updating its title")
        dest = default if default in paths else experience_filename(title, set(bundle) | set(result))
        for path in paths:
            result.pop(path)
            if path != dest:
                aliases[path] = dest
        result[dest] = (body + "\n").encode()

    if not aliases:
        return bundle, {}
    result = sync_experience_index(result, bundle)
    # Preserve links in files outside the model's edit scope. The generated index
    # has already been rebuilt, so a remaining reference needs a separate edit.
    retired = {p.rsplit("/", 1)[-1] for p in aliases}
    retained = {p.rsplit("/", 1)[-1] for p in result if experience_path(p)} - retired
    overlapping = sorted((name for name in retained if any(old in name for old in retired)),
                         key=len, reverse=True)
    for path, data in result.items():
        if path.lower().endswith((".md", ".markdown", ".mdx")):
            text = unquote(data.decode("utf-8", errors="replace"))
            for name in overlapping:
                text = text.replace(name, "")
            if any(name in text for name in retired):
                raise MethodologyOutputError("An existing Markdown reference would be broken by Topic replacement")
    if len(result["SKILL.md"]) > limits.max_file_bytes or experience_review_errors(bundle, result):
        raise MethodologyOutputError("Topic bundle did not pass experience validation")
    return result, aliases
