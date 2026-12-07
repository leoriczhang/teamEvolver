"""Compose a Skill's related experience into one file per Topic."""
from __future__ import annotations

import asyncio
import logging
import posixpath
import re
from urllib.parse import quote, unquote

from openai import APIError

from team_skills.evolution.experience import REQUEST_FRAMING, experience_filename, experience_title
from team_skills.evolution.methodology import MethodologyOutputError, _ask
from team_skills.library.experience_index import experience_link_target, sync_experience_index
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


async def merge_experience_topics(llm, *, name, bundle, topic_paths=(), required_paths=None):
    """Model calls operate on immutable bundle bytes, outside the write transaction."""
    files = {p: body for p, body in sorted(bundle.items()) if experience_path(p)}
    if len(files) < 2:
        return []
    if len(files) > _MAX_NOTES or sum(map(len, files.values())) > _MAX_BYTES:
        raise MethodologyOutputError("Topic inventory exceeds the model request limit")
    paths = {f"n{i}": path for i, path in enumerate(files, 1)}
    try:
        established = {i: experience_title(files[p].decode()) for i, p in paths.items() if p in topic_paths}
        payload = {
            "skill": name,
            "skill_md": bundle["SKILL.md"].decode()[:8000],
            "notes": {i: {"path": p, "markdown": files[p].decode()} for i, p in paths.items()},
            "established_topics": established,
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
        titles = [established[i] for i in sorted(ids) if established.get(i)]
        title = title.strip()
        plans.append((titles[0] if titles and title not in titles else title, ids))
    gate = asyncio.Semaphore(4)

    async def compose(title, ids):
        payload_for_topic = {"topic": title, "inputs": {i: payload["notes"][i]["markdown"] for i in ids}}
        correction = ""
        async with gate:
            for _ in range(2):
                result = await _ask(llm, COMPOSE_TOPIC + correction, payload_for_topic, "notes",
                                    timeout_seconds=100, max_tokens=16384)
                try:
                    body = _covered_body(result, ids)
                    return {"paths": [paths[i] for i in ids], "title": title, "markdown": body}
                except MethodologyOutputError as exc:
                    if correction:
                        raise
                    correction = (
                        f"\n上一次未通过核验：{exc}。从原始输入重新组织正文；"
                        "逐个复制全部输入 ID；section 填正文中相应二级或三级标题的原文。"
                    )

    results = await asyncio.gather(*(compose(title, ids) for title, ids in plans), return_exceptions=True)
    completed, skipped = [], 0
    for (_, ids), result in zip(plans, results, strict=True):
        if isinstance(result, (APIError, RuntimeError, TimeoutError, ValueError)):
            if required_paths is None or any(paths[i] in required_paths for i in ids):
                detail = f"Topic composition did not complete ({type(result).__name__})"
                raise MethodologyOutputError(detail) from result
            skipped += 1
        elif isinstance(result, BaseException):
            raise result
        else:
            completed.append(result)
    if skipped:
        logger.warning("Retained original files for %s unverified Topics in %s", skipped, name)
        if not completed and not required_paths:
            raise MethodologyOutputError("No planned Topic passed composition")
    return completed


def _section_title(text):
    return text.strip().lstrip("# ").rstrip("：:").strip()


def _covered_body(result, ids):
    coverage = result[0].get("coverage") if len(result) == 1 else None
    body = result[0].get("markdown") if len(result) == 1 else None
    headings = ({_section_title(heading) for level, heading in _HEADINGS.findall(body) if level != "#"}
                if isinstance(body, str) else set())
    if (not isinstance(coverage, list) or len(coverage) != len(ids)
            or any(not isinstance(row, dict) or row.get("id") not in ids
                   or not isinstance(row.get("section"), str)
                   or _section_title(row["section"]) not in headings or not str(row.get("retained") or "").strip()
                   for row in coverage)
            or {row["id"] for row in coverage} != set(ids)):
        raise MethodologyOutputError("缺少输入条目的来源覆盖，或 section 未引用正文小节")
    return body


def _redirect_experience_links(path, text, aliases):
    """Retarget local file references without touching URLs or prose."""
    directory = posixpath.dirname(path) or "."
    for old, new in aliases.items():
        relative = posixpath.relpath(old, directory)
        replacements = {relative: posixpath.relpath(new, directory)}
        if old != relative:
            replacements[old] = new
        for source, target in replacements.items():
            literals = "|".join(re.escape(value) for value in dict.fromkeys(
                (source, quote(source), experience_link_target(source))
            ))
            # A fragment link cannot be safely moved without knowing its new section.
            text = re.sub(r"([(`<])(?:" + literals + r")(?=[)`>])",
                          lambda match: match[1] + (target if match[1] == "`" else experience_link_target(target)),
                          text)
    return text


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
            original = data.decode("utf-8", errors="replace")
            updated = _redirect_experience_links(path, original, aliases)
            text = unquote(updated)
            for name in overlapping:
                text = text.replace(name, "")
            if any(name in text for name in retired):
                raise MethodologyOutputError("An existing Markdown reference would be broken by Topic replacement")
            if updated != original:
                if len(updated.encode()) > limits.max_file_bytes:
                    raise MethodologyOutputError("Topic link updates exceed the file size limit")
                result[path] = updated.encode()
    if len(result["SKILL.md"]) > limits.max_file_bytes or experience_review_errors(bundle, result):
        raise MethodologyOutputError("Topic bundle did not pass experience validation")
    return result, aliases
