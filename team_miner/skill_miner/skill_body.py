"""Integrate source batches into one method while retaining every accepted revision for audit."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from team_skills.library.frontmatter import render_skill_md
from teamEvolver.prompts.mining.artifacts import (
    INCREMENTAL_BODY_RULE as RULE,  # noqa: F401 - legacy import path
)

from . import bounded_compile_plan as planning

PROTOCOL = "te-incremental-skill-body.v1"


def previous_body(root: Path, name: str, section_count: int) -> dict:
    """Use the latest operational revision, retaining skipped batches in the coverage ledger."""
    latest = {"section_index": None, "sha256": "", "title": "", "content": "", "is_evidence": False}
    for index in range(section_count):
        path = root / "sections" / name / f"{index:08d}.json"
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Skill working copy must stay inside its frozen round")
        raw = path.read_text(encoding="utf-8")
        value = json.loads(raw)
        if value.get("schema_version") == planning.SECTION_SKIP_SCHEMA:
            planning.validate_section_skip(value, input_ids=value.get("input_ids", []))
            continue
        from .skill_body_insert import PROJECTION_SCHEMA, validate_projection

        if value.get("schema_version") == PROJECTION_SCHEMA:
            validate_projection(value, latest)
        else:
            planning.validate_section(value, input_ids=value.get("input_ids", []))
        latest = {"section_index": index, "sha256": hashlib.sha256(raw.encode()).hexdigest(),
                  "title": value["title"], "content": value["content"], "is_evidence": False}
    return latest


def iter_integrated_skill(candidate: dict, sections, *, expected_input_ids: list[str], source_refs: list[str]):
    """Coverage includes every intermediate revision and skip; only the latest body is rendered."""
    if not expected_input_ids or len(set(expected_input_ids)) != len(expected_input_ids):
        raise ValueError("An integrated Skill needs exact unique source coverage")
    if (not source_refs or len(source_refs) != len(set(source_refs))
            or any(not isinstance(ref, str) or not ref.startswith("viking://") for ref in source_refs)):
        raise ValueError("An integrated Skill needs exact original source references")
    covered, latest = set(), None
    for section in sections:
        ids = section.get("input_ids", [])
        if section.get("schema_version") == planning.SECTION_SKIP_SCHEMA:
            planning.validate_section_skip(section, input_ids=ids)
        else:
            from .skill_body_insert import PROJECTION_SCHEMA, validate_projection

            if section.get("schema_version") == PROJECTION_SCHEMA:
                validate_projection(section, latest or {"title": "", "content": ""})
            else:
                planning.validate_section(section, input_ids=ids)
            latest = section
        if covered.intersection(ids):
            raise ValueError("Integrated Skill source batches overlap")
        covered.update(ids)
    if covered != set(expected_input_ids):
        raise ValueError("Integrated Skill source coverage is incomplete")
    if latest is None:
        raise planning.NoOperationalSkillSectionsError("No operational method across the inspected source scope")
    label = "来源" if any("\u4e00" <= char <= "\u9fff" for char in latest["title"]) else "Sources"
    references = "\n".join("- " + ref for ref in source_refs)
    yield render_skill_md(name=candidate["name"], description=candidate["task"],
                          content=f"# {latest['title']}\n\n{latest['content']}\n\n## {label}\n\n{references}")
