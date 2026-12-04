"""Knowledge-point teaching compiler with model-owned incremental work selection."""

from teamEvolver.prompts.mining.knowledge_compiler_v2 import (
    POINT_AUTHORING_TEXT,
    POINT_PLANNING_TEXT,
    SKILL_BODY_TEMPLATE,
    SOURCE_INDEX_TEXT,
)

from .native_compiler import _asset_digest, _phase_scope

PROTOCOL = "te-knowledge-point-skill-mining.v2"

SOURCE_INDEX = _phase_scope("来源与修订定位", "extract：仅输出RecordResponse，不写成品文件") + SOURCE_INDEX_TEXT

POINT_PLANNING = _phase_scope("确定本轮写作范围", "reduce：仅派发RecordResponse，不写成品文件") + POINT_PLANNING_TEXT

POINT_AUTHORING = _phase_scope(
    "当前知识点的创建或修订", "synthesize：只输出当前point-batch的FileResponse"
) + POINT_AUTHORING_TEXT

AUXILIARY_FILES = {
    "references/source-index.md": SOURCE_INDEX,
    "references/point-planning.md": POINT_PLANNING,
    "references/point-authoring.md": POINT_AUTHORING,
}


SKILL_BODY = SKILL_BODY_TEMPLATE + "\ncompiler_assets_sha256: " + _asset_digest(AUXILIARY_FILES) + "\n"
