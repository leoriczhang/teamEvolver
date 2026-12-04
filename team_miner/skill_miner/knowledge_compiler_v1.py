"""Knowledge-point-owned teaching Skills with reusable, overlapping scenarios."""

from teamEvolver.prompts.mining.knowledge_compiler_v1 import (
    POINT_AUTHORING,
    POINT_PLANNING,
    SKILL_BODY_TEMPLATE,
    SOURCE_INDEX_TEXT,
)

from .native_compiler import _asset_digest, record_format_guidance

PROTOCOL = "te-knowledge-point-skill-mining.v1"


SOURCE_INDEX = SOURCE_INDEX_TEXT + record_format_guidance()

AUXILIARY_FILES = {
    "references/source-index.md": SOURCE_INDEX,
    "references/point-planning.md": POINT_PLANNING,
    "references/point-authoring.md": POINT_AUTHORING,
}


SKILL_BODY = SKILL_BODY_TEMPLATE + "\ncompiler_assets_sha256: " + _asset_digest(AUXILIARY_FILES) + "\n"
