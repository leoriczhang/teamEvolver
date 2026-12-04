"""Business compiler for one native OV task per mining round.

OV owns reading, semantic grouping, agent work and incremental target recall.
The host projects model-authored method receipts into its existing review UI.
"""

import hashlib
import json
import re
from pathlib import Path

from teamEvolver.prompts.mining.native import (
    EVIDENCE_POLICY_SCOPE,
    EVIDENCE_REVIEW,
    EVIDENCE_SCOPE,
    EXTRACT_DISPATCH,
    FILE_SUBMISSION,
    METHOD_PLANNING_SCOPE,
    METHOD_PLANNING_TEXT,
    NATIVE_PLAN_CONTRACT,
    NATIVE_SKILL_CLOSING,
    NATIVE_SKILL_INTRO,
    OUTPUT_CONTRACT_SCOPE,
    OUTPUT_CONTRACT_TEXT,
    PHASE_SCOPE_TEMPLATE,
    PLANNING_SCOPE,
    PLANNING_TEXT,
    RECORD_FORMAT_GUIDANCE_TEMPLATE,
    REDUCE_DISPATCH,
    REDUCE_DISPATCH_HEADING,
    RESOURCE_POLICY_TEMPLATE,
    RETRY_REVIEW_GUIDANCE,
    SOURCE_CONTEXT_INDEX,
    SOURCE_OBSERVATION_SCOPE,
    SOURCE_OBSERVATION_TEXT,
    SYNTHESIZE_DISPATCH,
    SYNTHESIZE_DISPATCH_HEADING,
    UNIT_DRAFT_SCOPE,
    UNIT_DRAFT_TEXT,
    UNIT_REVIEW_SCOPE,
    UNIT_REVIEW_TEXT,
)

PROTOCOL = "te-native-mining.v1"
METHOD_SCHEMA = "skill-miner.method.v1"
NOTES_SCHEMA = "skill-miner.notes.v1"


RECORD_FORMAT_POLICY = "te-scalar-record-fields.v1"


def record_format_guidance() -> str:
    """Versioned intermediate-record guidance, frozen in new compilers and explicit retries."""
    return (
        RECORD_FORMAT_GUIDANCE_TEMPLATE.format(RECORD_FORMAT_POLICY=RECORD_FORMAT_POLICY)
    )


def _phase_scope(title: str, applicability: str) -> str:
    """Attachments may be shared by OV; applicability is part of each resource."""
    return (
        PHASE_SCOPE_TEMPLATE.format(title=title, applicability=applicability)
    )


COMPONENT_PROTOCOL = "te-native-components.v2"
SOURCE_CONTEXT_PROTOCOL = "te-file-source-context-index.v1"


PLANNING = _phase_scope(*PLANNING_SCOPE) + PLANNING_TEXT

SOURCE_OBSERVATION = (
    _phase_scope(*SOURCE_OBSERVATION_SCOPE) + SOURCE_OBSERVATION_TEXT + SOURCE_CONTEXT_INDEX + record_format_guidance()
)

METHOD_PLANNING = _phase_scope(*METHOD_PLANNING_SCOPE) + METHOD_PLANNING_TEXT

UNIT_DRAFT = _phase_scope(*UNIT_DRAFT_SCOPE) + UNIT_DRAFT_TEXT

UNIT_REVIEW = _phase_scope(*UNIT_REVIEW_SCOPE) + UNIT_REVIEW_TEXT + FILE_SUBMISSION


OUTPUT_CONTRACT = _phase_scope(*OUTPUT_CONTRACT_SCOPE) + OUTPUT_CONTRACT_TEXT


AUXILIARY_FILES = {
    "references/source-observation.md": SOURCE_OBSERVATION,
    "references/method-planning.md": METHOD_PLANNING,
    "references/unit-draft.md": UNIT_DRAFT,
    "references/unit-review.md": UNIT_REVIEW,
    "references/output-contract.md": OUTPUT_CONTRACT,
    "references/evidence-policy.md": _phase_scope(*EVIDENCE_SCOPE) + EVIDENCE_POLICY_SCOPE
    + EVIDENCE_REVIEW,
}
RESOURCE_POLICY = "te-declared-skill-resources.v1"
GUIDANCE_START = "\n<te_native_request_contract>\n"
GUIDANCE_END = "\n</te_native_request_contract>\n"


def retry_review_guidance() -> str:
    """Review inherited artifacts against the existing task, without adding factual Evidence."""
    return (
        RETRY_REVIEW_GUIDANCE
    )


def resource_policy(files: dict[str, str]) -> str:
    """Declare actual package resources, without inventing optional schema reference files."""
    inventory = json.dumps(sorted(files), ensure_ascii=False)
    return (
        RESOURCE_POLICY_TEMPLATE.format(RESOURCE_POLICY=RESOURCE_POLICY, inventory=inventory)
    )


def request_guidance(files: dict[str, str]) -> str:
    """Declare the frozen package boundary without changing the compiler's business instructions."""
    return GUIDANCE_START + resource_policy(files) + GUIDANCE_END


def _asset_digest(files: dict[str, str]) -> str:
    hashes = {name: hashlib.sha256(body.encode()).hexdigest() for name, body in files.items()}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


STAGE_DISPATCH_PROTOCOL = "te-native-stage-dispatch.v1"

# Short complete instructions are copied to the three OV Transform contracts.
# A generated Record's own payload appears under payload.fields in later assignments.


SKILL_BODY = (
    NATIVE_SKILL_INTRO + PLANNING + NATIVE_PLAN_CONTRACT + EXTRACT_DISPATCH
    + REDUCE_DISPATCH_HEADING + REDUCE_DISPATCH + SYNTHESIZE_DISPATCH_HEADING + SYNTHESIZE_DISPATCH
    + NATIVE_SKILL_CLOSING + "\ncompiler_assets_sha256: " + _asset_digest(AUXILIARY_FILES) + "\n"
)


def freeze_assets(root: Path, body: str) -> None:
    """Freeze default references before a job becomes visible; bind them through the main Skill hash."""
    match = re.search(r"(?m)^compiler_assets_sha256: ([a-f0-9]{64})$", body)
    if match is None:
        return
    from .knowledge_compiler import AUXILIARY_FILES as POINT_FILES
    from .knowledge_compiler_v1 import AUXILIARY_FILES as POINT_V1_FILES
    from .knowledge_compiler_v2 import AUXILIARY_FILES as POINT_V2_FILES
    from .knowledge_compiler_v3 import AUXILIARY_FILES as POINT_V3_FILES
    from .knowledge_compiler_v4 import AUXILIARY_FILES as POINT_V4_FILES
    from .knowledge_compiler_v5 import AUXILIARY_FILES as POINT_V5_FILES
    from .knowledge_compiler_v6 import AUXILIARY_FILES as POINT_V6_FILES
    from .knowledge_compiler_v7 import AUXILIARY_FILES as POINT_V7_FILES
    from .skill_router_compiler import AUXILIARY_FILES as ROUTER_FILES
    from .skill_router_compiler_v3 import AUXILIARY_FILES as ROUTER_V3_FILES
    from .task_compiler import AUXILIARY_FILES as TASK_FILES
    files = next((bundle for bundle in
                  (AUXILIARY_FILES, TASK_FILES, POINT_V1_FILES, POINT_V2_FILES,
                   POINT_V3_FILES, POINT_V4_FILES, POINT_V5_FILES, POINT_V6_FILES, POINT_V7_FILES, POINT_FILES,
                   ROUTER_V3_FILES, ROUTER_FILES)
                  if match[1] == _asset_digest(bundle)), None)
    if files is None:
        raise ValueError("编译Skill引用的附件版本不可用，请保留对应冻结附件或恢复默认模板")
    assets = root / "compiler-assets"
    for name, content in files.items():
        path = assets / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    (assets / "manifest.json").write_text(json.dumps({
        name: hashlib.sha256(text.encode()).hexdigest() for name, text in files.items()
    }, indent=2), encoding="utf-8")


def frozen_assets(root: Path, body: str) -> dict[str, str] | None:
    match = re.search(r"(?m)^compiler_assets_sha256: ([a-f0-9]{64})$", body)
    if match is None:
        return None  # Historical standalone compiler; never invent its attachments.
    assets = root / "compiler-assets"
    manifest_path = assets / "manifest.json"
    if assets.is_symlink() or manifest_path.is_symlink():
        raise ValueError("编译Skill附件目录或清单不能是符号链接")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or not manifest or len(manifest) > 128:
        raise ValueError("编译Skill附件清单无效")
    files = {}
    for name, digest in manifest.items():
        if not isinstance(name, str) or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("编译Skill附件路径或摘要无效")
        path = assets / name
        if path.is_symlink() or assets.resolve() not in path.resolve().parents:
            raise ValueError("编译Skill附件路径越界")
        text = path.read_text(encoding="utf-8")
        if hashlib.sha256(text.encode()).hexdigest() != digest:
            raise ValueError("编译Skill冻结附件已改变")
        files[name] = text
    if _asset_digest(files) != match[1]:
        raise ValueError("编译Skill附件清单已改变")
    return files


def compiler_integrity_view(detail: dict, body: str, package: str) -> dict:
    """Recognize OV's exact public-digest privacy template, never an arbitrary hash difference.

    The caller first verifies the restored content is byte-for-byte the frozen body.
    OV's manifest hashes its stored template, while content hashes the restored view.
    Bind both views deterministically for this one non-secret metadata field.
    """
    match = re.search(r"(?m)^compiler_assets_sha256: ([a-f0-9]{64})$", body)
    if match is None or detail.get("content") != body:
        return detail
    masked = body[:match.start(1)] + "{{ov_privacy:skill:" + package + ":compiler_assets_sha256}}" + body[match.end(1):]
    stored_sha = hashlib.sha256(masked.encode()).hexdigest()
    restored_sha = hashlib.sha256(body.encode()).hexdigest()
    entries = detail.get("files")
    if not isinstance(entries, list):
        return detail
    return {**detail, "files": [
        {**entry, "sha256": restored_sha}
        if isinstance(entry, dict) and entry.get("path") == "SKILL.md" and entry.get("sha256") == stored_sha
        else entry for entry in entries
    ]}


def is_native(job: dict) -> bool:
    return job.get("execution_protocol") == PROTOCOL
