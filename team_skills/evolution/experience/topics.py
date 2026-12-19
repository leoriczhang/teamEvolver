"""Compose a Skill's related experience into one file per Topic."""
from __future__ import annotations

import asyncio
import json
import logging
import posixpath
import re
from collections import defaultdict
from urllib.parse import quote, unquote, urlsplit

from openai import APIError

from team_skills.evolution.experience.notes import REQUEST_FRAMING, experience_filename, experience_title
from team_skills.evolution.methodology import MethodologyOutputError, _ask
from team_skills.library.experience_index import experience_link_target, sync_experience_index
from team_skills.library.publication_policy import (
    experience_path,
    experience_review_errors,
    safe_experience_markdown,
)
from team_skills.prompt_studio.catalog import effective_prompt
from teamEvolver.prompt_runtime import selected
from teamEvolver.prompts.experience.maintenance import (
    COMPOSE_TOPIC,
    MERGE_EXPERIENCE_TOPICS,
    RESCAN_EXPERIENCE_TOPICS,
    REVIEW_TOPIC,
)

_COMPACT_INDEX_AT = 40
_MAX_PLANNING_BYTES = 900 * 1024
_HEADINGS = re.compile(r"(?m)^(#{1,6})[ \t]+(.+)$")
_GENERIC = {"适用情形", "适用场景", "做法", "核验", "when to use", "procedure", "verification"}
_SCENE = re.compile(r"(?im)^(?:适用场景[：:]|Applicable scenarios:)\s*\S")
logger = logging.getLogger(__name__)


def _topic_chat_options(llm):
    host = urlsplit(str(getattr(llm, "base_url", ""))).hostname or ""
    return {"extra_body": {"thinking": {"type": "disabled"}}} if host.endswith(".volces.com") else {}


def _planning_card(path, markdown):
    lines = [line.strip() for line in markdown.splitlines() if line.strip()]
    return {
        "path": path,
        "title": experience_title(markdown),
        "scenarios": next((line[:360] for line in lines if _SCENE.match(line)
                           or line.startswith(("适用情形：", "适用情形:"))), ""),
        "headings": [heading[:100] for _, heading in _HEADINGS.findall(markdown)][:8],
        "excerpt": "\n".join(lines[2:])[:520],
    }


def _compact_card(card):
    return {
        "title": card["title"],
        "scenarios": card["scenarios"][:200],
        "headings": [heading[:65] for heading in card["headings"][:4]],
        "excerpt": card["excerpt"][:160],
    }


def _planning_inventory(payload, originals, budget):
    """Include complete notes when possible; otherwise grow excerpts within the same budget."""
    if not budget:
        return payload
    budget = min(int(budget), _MAX_PLANNING_BYTES)
    def size(value):
        return len(json.dumps(value, ensure_ascii=False).encode())

    cards = payload["notes"]
    if size(payload) > budget:
        cards = {i: {"title": card["title"][:120]} for i, card in cards.items()}
        payload = {**payload, "notes": cards}
        if size(payload) > budget:
            raise MethodologyOutputError("Topic titles and identifiers exceed the configured planning budget")
    if sum(map(len, originals.values())) <= budget:
        full = {**payload, "notes": {i: {**card, "markdown": originals[i]} for i, card in cards.items()}}
        if size(full) <= budget:
            return full
    fallback = payload
    upper = min(budget, max(map(len, originals.values())))
    lower = 0
    while lower <= upper:
        length = (lower + upper) // 2
        candidate = {**payload, "notes": {
            i: {**card, "markdown": originals[i][:length], "markdown_truncated": length < len(originals[i])}
            for i, card in cards.items()
        }}
        if size(candidate) <= budget:
            fallback, lower = candidate, length + 1
        else:
            upper = length - 1
    return fallback


def _established_title(markdown):
    headings = [_section_title(h).casefold() for level, h in _HEADINGS.findall(markdown) if level != "#"]
    return experience_title(markdown) if headings and not set(headings) & _GENERIC else ""


def _topic_plans(groups, paths, established, repeated):
    plans, seen = [], set()
    for group in groups:
        ids, title = group.get("ids"), group.get("title")
        if not isinstance(ids, list) or any(not isinstance(i, str) or i not in paths for i in ids):
            raise MethodologyOutputError("分组包含未知 ID")
        if len(ids) < 2:
            continue  # A singleton is an unchanged file.
        if len(set(ids)) != len(ids) or seen.intersection(ids):
            raise MethodologyOutputError("同一个 ID 出现在同组或多个组")
        if not isinstance(title, str) or not title.strip():
            raise MethodologyOutputError("分组缺少标题")
        seen.update(ids)
        rename = isinstance(group.get("rename_reason"), str) and bool(group["rename_reason"].strip())
        plans.append((title.strip(), set(ids), rename))
    # Equal explicit titles are an identity hint, not a semantic classifier.
    # Retain all of their originals in the same composition job even if the model omits one.
    for title, ids in repeated:
        joined = [(label, members, rename) for label, members, rename in plans if ids & members]
        if len(joined) > 1:
            raise MethodologyOutputError("同标题的重复稿被拆进了不同组")
        if joined:
            _, members, _ = joined[0]
            members.update(ids)
        else:
            plans.append((title, set(ids), False))
    result = []
    for title, members, rename in plans:
        ids = [i for i in paths if i in members]
        titles = {established[i] for i in ids if established.get(i)}
        # A single existing topic is a stable anchor. When joining two existing
        # topics, either old title may cover only one branch of the new article.
        result.append((next(iter(titles)) if len(titles) == 1 and not rename else title, ids))
    return result


async def merge_experience_topics(llm, *, name, bundle, topic_paths=(), required_paths=None, planning_max_bytes=0):
    """Model calls operate on immutable bundle bytes, outside the write transaction."""
    files = {p: body for p, body in sorted(bundle.items()) if experience_path(p)}
    if len(files) < 2:
        return []
    paths = {f"n{i}": path for i, path in enumerate(files, 1)}
    try:
        originals = {i: files[p].decode() for i, p in paths.items()}
        cards = {i: _planning_card(p, originals[i]) for i, p in paths.items()}
        established = {i: title for i, path in paths.items() if path in topic_paths
                       and (title := _established_title(originals[i]))}
        by_title = defaultdict(set)
        for i, card in cards.items():
            if card["title"]:
                by_title[card["title"]].add(i)
        repeated = [(title, ids) for title, ids in by_title.items() if len(ids) > 1]
        payload = _planning_inventory({
            "skill": name,
            "skill_md": re.split(
                r"(?m)^## 经验库｜按适用场景读正文\s*$", bundle["SKILL.md"].decode(), maxsplit=1,
            )[0][:4000],
            "notes": ({i: _compact_card(card) for i, card in cards.items()}
                      if len(cards) > _COMPACT_INDEX_AT else cards),
            "established_topics": established,
            "same_title_sets": [[i for i in paths if i in ids] for _, ids in repeated],
            "incoming_ids": [i for i, path in paths.items() if path in (required_paths or ())],
        }, originals, planning_max_bytes)
    except UnicodeDecodeError as exc:
        raise MethodologyOutputError("Topic input was not valid UTF-8") from exc
    chat_options = _topic_chat_options(llm)
    instruction = effective_prompt("experience_merge", MERGE_EXPERIENCE_TOPICS)
    for attempt in range(2):
        groups = await _ask(llm, instruction, payload, "topics",
                            max_tokens=8192 if planning_max_bytes else 4096, chat_options=chat_options)
        try:
            plans = _topic_plans(groups, paths, established, repeated)
            break
        except MethodologyOutputError as exc:
            if attempt:
                raise
            instruction += (
                f"\n上次分组未通过核验：{exc}。重新分组。每个 ID 最多出现一次，"
                "有多个可能归属时选主任务，宁可保留独立条目。只返回多条归并的组。"
            )

    rejected = {}

    async def compose(title, ids):
        payload_for_topic = {"topic": title, "inputs": {i: originals[i] for i in ids}}
        correction = ""
        for attempt in range(2):
            try:
                result = await _ask(llm, effective_prompt("experience_compose", COMPOSE_TOPIC) + correction,
                                    payload_for_topic, "notes", max_tokens=8192, chat_options=chat_options)
                body = _covered_body(result, ids)
                _validate_topic_markdown(title, body.strip())
                decision, reason = await review_topic(
                    llm, {**payload_for_topic, "skill_md": payload["skill_md"], "draft": body},
                    chat_options=chat_options,
                )
                if decision == "reject":
                    rejected[tuple(ids)] = reason
                    logger.warning("Retained %s original notes in %s after Topic review", len(ids), name)
                    return None
                if decision == "revise":
                    if attempt:
                        rejected[tuple(ids)] = reason
                        logger.warning("Retained %s original notes in %s after Topic revision", len(ids), name)
                        return None
                    payload_for_topic["review_feedback"] = reason
                    continue
                return {"paths": [paths[i] for i in ids], "title": title, "markdown": body}
            except MethodologyOutputError as exc:
                if attempt:
                    raise
                correction = (
                    f"\n上一次未通过核验：{exc}。从原始输入重新组织正文；"
                    "逐个复制全部输入 ID；section 填正文中相应二级或三级标题的原文。"
                )

    results = await asyncio.gather(*(compose(title, ids) for title, ids in plans), return_exceptions=True)
    completed, accepted_ids, skipped = [], set(), 0
    for (_, ids), result in zip(plans, results, strict=True):
        if isinstance(result, (APIError, RuntimeError, TimeoutError, ValueError)):
            if required_paths is None or any(paths[i] in required_paths for i in ids):
                detail = f"Topic composition did not complete for {len(ids)} inputs ({type(result).__name__})"
                raise MethodologyOutputError(detail) from result
            skipped += 1
        elif isinstance(result, BaseException):
            raise result
        elif result is not None:
            completed.append(result)
            accepted_ids.update(ids)
    if skipped:
        logger.warning("Retained original files for %s unverified Topics in %s", skipped, name)
        if not completed and not required_paths:
            raise MethodologyOutputError("No planned Topic passed composition")
    residual = {i: path for i, path in paths.items() if i not in accepted_ids}
    if len(residual) >= 2:
        scanned = await _rescan(
            llm, name=name, payload=payload, originals=originals, residual=residual,
            rejected=rejected, budget=planning_max_bytes, chat_options=chat_options,
        )
        for item in await asyncio.gather(*(compose(*plan) for plan in scanned), return_exceptions=True):
            if isinstance(item, (APIError, RuntimeError, TimeoutError, ValueError)):
                logger.warning("Kept original experience after Topic rescan for %s (%s)", name, type(item).__name__)
            elif isinstance(item, BaseException):
                raise item
            elif item is not None:
                completed.append(item)
    return completed


async def _rescan(llm, *, name, payload, originals, residual, rejected, budget, chat_options):
    """One retry over unresolved originals, without undoing any verified Topic."""
    same_title_sets = [[i for i in ids if i in residual] for ids in payload["same_title_sets"]]
    same_title_sets = [ids for ids in same_title_sets if len(ids) > 1]
    established = {i: title for i, title in payload["established_topics"].items() if i in residual}
    try:
        cards = {i: _planning_card(path, originals[i]) for i, path in residual.items()}
        rescan = _planning_inventory({
            "skill": name, "skill_md": payload["skill_md"],
            "notes": ({i: _compact_card(card) for i, card in cards.items()}
                      if len(cards) > _COMPACT_INDEX_AT else cards),
            "incoming_ids": [i for i in payload["incoming_ids"] if i in residual],
            "established_topics": established, "same_title_sets": same_title_sets,
            "rejected_groups": [{"ids": list(ids), "reason": reason[:250]} for ids, reason in rejected.items()],
        }, {i: originals[i] for i in residual}, budget)
        proposed = await _ask(llm, effective_prompt("experience_rescan", RESCAN_EXPERIENCE_TOPICS),
                              rescan, "topics", max_tokens=4096, chat_options=chat_options)
        plans = _topic_plans(proposed, residual, established, [(payload["notes"][ids[0]]["title"], set(ids))
                                                               for ids in same_title_sets])
    except (APIError, RuntimeError, TimeoutError, ValueError) as exc:
        logger.warning("Topic rescan skipped for %s (%s)", name, type(exc).__name__)
        return []
    excluded = {frozenset(ids) for ids in rejected}
    return [(title, ids) for title, ids in plans if frozenset(ids) not in excluded]


async def review_topic(llm, payload, *, chat_options):
    rows = await _ask(llm, selected("experience_review", REVIEW_TOPIC), payload, "checks",
                      max_tokens=1024, chat_options=chat_options)
    decision = rows[0].get("decision") if len(rows) == 1 else None
    reason = rows[0].get("reason") if len(rows) == 1 else None
    if decision not in ("accept", "reject", "revise") or not isinstance(reason, str) or not reason.strip():
        raise MethodologyOutputError("Topic responsibility review returned no valid decision")
    return decision, reason.strip()[:500]


def _section_title(text):
    return text.strip().lstrip("# ").rstrip("：:").strip()


def _covered_body(result, ids):
    coverage = result[0].get("coverage") if len(result) == 1 else None
    body = result[0].get("markdown") if len(result) == 1 else None
    headings = ({_section_title(heading) for level, heading in _HEADINGS.findall(body) if level != "#"}
                if isinstance(body, str) else set())
    if (not isinstance(coverage, list)
            or any(not isinstance(row, dict) or row.get("id") not in ids
                   or not isinstance(row.get("section"), str)
                   or _section_title(row["section"]) not in headings or not str(row.get("retained") or "").strip()
                   for row in coverage)
            or {row["id"] for row in coverage} != set(ids)
            or len({(row["id"], _section_title(row["section"])) for row in coverage}) != len(coverage)):
        raise MethodologyOutputError("缺少输入条目的来源覆盖，或 section 未引用正文小节")
    return body


def _validate_topic_markdown(title, body):
    headings = _HEADINGS.findall(body)
    names = [_section_title(h).casefold() for _, h in headings]
    if (not body.startswith(f"# {title}\n") or [h for level, h in headings if level == "#"] != [title]
            or len(headings) < 2 or len(set(names)) != len(names) or set(names[1:]) & _GENERIC
            or not _SCENE.search(body.split("\n## ", 1)[0])
            or not safe_experience_markdown(body) or REQUEST_FRAMING.search(body)):
        raise MethodologyOutputError("主题正文无效：使用原题作为唯一一级标题，写适用场景，"
                                     "每节标题用具体动作，不得重复或使用通用标题")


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
        _validate_topic_markdown(title, body)
        if title.casefold() in titles or len(body.encode()) + 1 > limits.max_file_bytes:
            raise MethodologyOutputError("Topic title is repeated or exceeds the file size limit")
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
