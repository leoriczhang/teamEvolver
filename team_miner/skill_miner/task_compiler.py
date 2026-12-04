"""Task-owned teaching Skills; the historical native compiler remains available."""

from teamEvolver.prompts.mining.task_compiler import (
    SKILL_BODY_TEMPLATE,
    SOURCE_INDEX_TEXT,
    TASK_AUTHORING,
    TASK_PLANNING,
)

from .native_compiler import _asset_digest, record_format_guidance

PROTOCOL = "te-task-skill-mining.v1"
COMPLETION_POLICY = "te-compile-finished.v1"


SOURCE_INDEX = SOURCE_INDEX_TEXT + record_format_guidance()

AUXILIARY_FILES = {
    "references/source-index.md": SOURCE_INDEX,
    "references/task-planning.md": TASK_PLANNING,
    "references/task-authoring.md": TASK_AUTHORING,
}


SKILL_BODY = SKILL_BODY_TEMPLATE + "\ncompiler_assets_sha256: " + _asset_digest(AUXILIARY_FILES) + "\n"
