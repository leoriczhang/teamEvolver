# ruff: noqa: F401
# Imports are part of the explicit compatibility surface consumed by split mixins.
"""OpenViking Compile orchestration for Skill mining.

The module deliberately owns only local control-plane state and artifact
materialisation.  OpenViking I/O stays in the FastAPI bridge, where account
headers and request-scoped authentication already live.  Completed bundles are
written into the historical ``mining_jobs/<job>/workspace`` layout so the
existing Candidate Review and True Replay hand-off remains unchanged.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import uuid
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from team_replay.datasets.schema import document_skill_ids
from team_skills.library.frontmatter import parse_skill_md_text
from teamEvolver.prompts.mining.common import (
    LEGACY_MINER_SKILL_BODY,
    MULTI_MINER_OUTPUT_RULES,
    MULTI_MINER_PLANNING_RULES,
)

from . import benchmark_format
from .compile_strategy import (
    compiler_execution_guidance,
    mining_policy_block,
    multi_compiler_execution_guidance,
    register_owned_compiler_policy,
)
from .dataset_view import dataset_markdown
from .output_language import OUTPUT_LANGUAGE_GUIDANCE

SKILL_NAME = "skill-miner-compile-v1"
SKILL_URI = f"viking://agent/skills/{SKILL_NAME}"
RUNS_ROOT = "viking://resources/agent_skill_workspace/runs"
SOURCE_TAG_SKILL = "skill"
SOURCE_TAG_KNOWLEDGE = "knowledge"
SOURCE_TAGS = frozenset({SOURCE_TAG_SKILL, SOURCE_TAG_KNOWLEDGE})
DEFAULT_KNOWLEDGE_SOURCE_URI = "viking://resources/agent_knowledge_workspace/input/raw_knowledge_base"
ACTIVE_JOB_STATES = {"preparing", "queued", "running", "stopping"}
TERMINAL_JOB_STATES = {"succeeded", "failed", "stopped", "interrupted"}
MAX_PARALLEL_JOBS = 8
REVIEW_SCHEMA_VERSION = "skill-miner.review.v1"
MAX_REVIEW_QUESTIONS = 50
MAX_SUPPLEMENT_CHARACTERS = 100_000
MAX_SKILL_FRONTMATTER_CHARACTERS = 64 * 1024
RECOVERABLE_IDENTITY_ERROR = "Prior candidate name cannot silently change its canonical workflow; use explicit reuse"


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(64 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _skill_metadata(path: Path) -> dict | None:
    """Read bounded frontmatter and verify all UTF-8 bytes without retaining the body."""
    try:
        with path.open("r", encoding="utf-8") as stream:
            first = stream.readline(MAX_SKILL_FRONTMATTER_CHARACTERS + 1)
            if not re.fullmatch(r"---[ \t]*\n", first):
                return None
            header, size = [first], len(first)
            while True:
                line = stream.readline(MAX_SKILL_FRONTMATTER_CHARACTERS - size + 1)
                size += len(line)
                if size > MAX_SKILL_FRONTMATTER_CHARACTERS:
                    raise ValueError("SKILL.md frontmatter 不能超过 64K 字符；正文没有此限制")
                if not line:
                    return None
                header.append(line)
                if re.fullmatch(r"---[ \t]*(?:\n|$)", line):
                    break
            metadata = parse_skill_md_text("".join(header))
            # A valid header alone cannot hide a broken or incomplete UTF-8
            # sequence later in the body. This read is bounded independently
            # of the total Skill length.
            while stream.read(64 * 1024):
                pass
            return metadata
    except OSError:
        return None
    except UnicodeError as exc:
        raise ValueError("SKILL.md 必须为完整有效的 UTF-8 文本") from exc

SKILL_BODY = LEGACY_MINER_SKILL_BODY

SKILL_BODY += "\n## Output language\n\n" + OUTPUT_LANGUAGE_GUIDANCE + "\n"

LEGACY_SKILL_BODY = SKILL_BODY + compiler_execution_guidance()
SKILL_BODY = (
    SKILL_BODY.replace(
        "into one evidence-grounded Skill Candidate and its Test Dataset.",
        "into an evidence-grounded Skill Candidate collection with independent Test Datasets.",
    )
    .replace(
        "produce one\nreviewable Skill Candidate.",
        "plan and produce an evidence-grounded\nSkill Candidate collection.",
    )
    .replace(
        "- Produce exactly one Skill Candidate and use a lowercase kebab-case skill name.",
        MULTI_MINER_PLANNING_RULES,
    )
    .replace(
        "Write the following files below the requested output directory:",
        MULTI_MINER_OUTPUT_RULES,
    )
)
SKILL_BODY += multi_compiler_execution_guidance()
# Exact owned defaults remain recognizable for fresh auxiliary stages on an
# already frozen round. Arbitrary custom text is never inferred or stripped.
register_owned_compiler_policy(LEGACY_SKILL_BODY)
register_owned_compiler_policy(SKILL_BODY)
SKILL_BODY += mining_policy_block()
register_owned_compiler_policy(SKILL_BODY)
MAX_CANDIDATES = 8
PLAN_SCHEMA_VERSION = "skill-miner.plan.v1"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _safe_slug(value: Any, fallback: str = "skill-mining") -> str:
    raw = str(value or "").strip().lower().replace("_", "-")
    slug = re.sub(r"[^a-z0-9\-]+", "-", raw)
    return "-".join(part for part in slug.split("-") if part)[:48] or fallback


def source_id(account: str, uri: str) -> str:
    digest = hashlib.sha256(f"{account}|{uri.rstrip('/')}".encode("utf-8")).hexdigest()[:20]
    return f"ovsrc-{digest}"


def normalize_source_tags(value: Any, *, default: tuple[str, ...] = ()) -> list[str]:
    """Return stable source-purpose tags and reject unknown or empty selections."""
    raw = default if value is None else value
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple, set, frozenset)):
        raise ValueError("知识源用途标签格式无效")
    tags: list[str] = []
    for item in raw:
        tag = str(item or "").strip().lower()
        if tag not in SOURCE_TAGS:
            raise ValueError(f"不支持的知识源用途标签：{tag or '(empty)'}")
        if tag not in tags:
            tags.append(tag)
    if not tags:
        raise ValueError("请至少选择一种知识源用途")
    return [tag for tag in (SOURCE_TAG_SKILL, SOURCE_TAG_KNOWLEDGE) if tag in tags]


def source_has_tag(record: dict[str, Any], tag: str) -> bool:
    # Records created before the unified source registry were Skill-only.
    return tag in normalize_source_tags(record.get("tags"), default=(SOURCE_TAG_SKILL,))


def validate_resource_uri(value: Any, *, allow_root: bool = False) -> str:
    uri = str(value or "").strip().rstrip("/")
    prefix = "viking://resources"
    if (not allow_root and uri == prefix) or not (uri == prefix or uri.startswith(f"{prefix}/")):
        raise ValueError("知识源必须是 OpenViking Resources 下的目录")
    relative = uri[len(prefix) :].lstrip("/")
    if len(uri) > 1000 or any(part in {"", ".", ".."} for part in relative.split("/") if relative):
        raise ValueError("OpenViking 目录路径无效")
    return uri


def validate_descendant(root_uri: str, value: Any, *, allow_root: bool = True) -> str:
    root = validate_resource_uri(root_uri)
    uri = validate_resource_uri(value)
    if uri == root and allow_root:
        return uri
    if not uri.startswith(f"{root}/"):
        raise ValueError("文件路径不在所选知识源目录内")
    return uri
