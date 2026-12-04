"""Finite, provenance-preserving default plan for the OV Skill Candidate compiler."""

import hashlib
import json
import re
from importlib import import_module

from teamEvolver.prompts.mining.artifacts import ADDITIVE_BODY_PATCH_RULE, BODY_INSERT_RULE, INCREMENTAL_BODY_RULE
from teamEvolver.prompts.mining.common import (
    BOUNDED_PACKET_INTRO,
    CASE_BLUEPRINT,
    COMPILE_CONTRACT,
    COMPILE_PLAN,
    DEFAULT_MINING_POLICY,
    EXTRACT_ROUTING_RULES_V2,
    MULTI_COMPILE_PLAN,
    MULTI_EVIDENCE_GUIDANCE,
    STAGE_RULES,
    UNUSED_EXTRACT_STAGE,
    WORKFLOW_PLANNING_RULE,
)
from teamEvolver.prompts.mining.rendering import (
    BODY_INSERT_FALLBACK,
    BOUNDED_ORCHESTRATION_GUIDANCE,
    CASE_BATCH_ASSIGNMENT_TEMPLATE,
    CASE_BATCH_DEFERRED_RULE,
    CASE_BATCH_INPUT_TEMPLATE,
    CASE_BATCH_OUTPUT_RULES,
    COMPILE_STAGE_ASSIGNMENT,
    COMPILE_TRANSFORM_SETTINGS,
    COMPILER_EVIDENCE_GUIDANCE,
    COMPILER_FINITE_PLAN,
    DEFERRED_CASE_RULE,
    EXTRACT_BATCH_ASSIGNMENT_TEMPLATE,
    EXTRACT_BATCH_INPUT_TEMPLATE,
    EXTRACT_BATCH_OUTPUT_RULES,
    MERGE_BATCH_ASSIGNMENT_TEMPLATE,
    MERGE_BATCH_INPUT_TEMPLATE,
    MERGE_BATCH_OUTPUT_RULES,
    REFINEMENT_PLAN_RULES,
    SINGLE_STAGE_ASSIGNMENT,
    SINGLE_STAGE_OUTPUT_RULES,
    STAGE_BATCH_ASSIGNMENT_TEMPLATE,
    STAGE_BATCH_INPUT_TEMPLATE,
    STAGE_BATCH_OUTPUT_RULES,
    STAGED_COMPILE_GUIDANCE,
)

from .output_language import OUTPUT_LANGUAGE_GUIDANCE

TE_STAGED_COMPILE = "te-staged-compile.v1"
MINING_POLICY_SCHEMA = "te-mining-policy.v1"
# File Maps stay independently bounded; sharing admission avoids repeated Native startup.
MAX_FILE_MAP_PACKETS = 8
_OWNED_COMPILER_POLICIES: dict[str, dict] = {}
_OWNED_POLICY_FRAMES: set[str] = set()
_POLICY_BLOCK = re.compile(r"(?m)^```te-mining-policy\.v1[ \t]*\n(.*?)\n```[ \t]*(?=\n|$)", re.DOTALL)


def _body_sha(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def mining_policy_block(common: str = DEFAULT_MINING_POLICY, stages: dict[str, str] | None = None) -> str:
    """Encode explicit policy without modifying the caller's rule text."""
    policy = {"schema_version": MINING_POLICY_SCHEMA, "common": common, "stages": stages or {}}
    _validate_mining_policy(policy)
    return "\n## TE mining business policy\n\n```te-mining-policy.v1\n" + json.dumps(
        policy, ensure_ascii=False, indent=2
    ) + "\n```\n"


def _validate_mining_policy(policy: object) -> dict:
    if not isinstance(policy, dict) or set(policy) != {"schema_version", "common", "stages"}:
        raise ValueError("Mining policy must contain exactly schema_version, common and stages")
    if policy["schema_version"] != MINING_POLICY_SCHEMA:
        raise ValueError("Unsupported mining business policy schema")
    if not isinstance(policy["common"], str) or not policy["common"].strip():
        raise ValueError("Mining policy common rules must be nonempty text")
    stages = policy["stages"]
    if not isinstance(stages, dict) or any(
        not isinstance(key, str)
        or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", key)
        or not isinstance(value, str)
        or not value.strip()
        for key, value in stages.items()
    ):
        raise ValueError("Mining policy stages must map safe stage names to nonempty rule text")
    # A JSON roundtrip isolates registration from mutable caller mappings, without
    # normalizing or truncating the policy strings themselves.
    return json.loads(json.dumps(policy, ensure_ascii=False))


def _unique_policy_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Mining business policy cannot contain duplicate JSON keys")
        result[key] = value
    return result


def register_owned_compiler_policy(body: str, common: str = DEFAULT_MINING_POLICY) -> None:
    """Register only locally constructed default templates, never user freeform text."""
    policy = _validate_mining_policy({"schema_version": MINING_POLICY_SCHEMA, "common": common, "stages": {}})
    _OWNED_COMPILER_POLICIES[_body_sha(body)] = policy
    matches = list(_POLICY_BLOCK.finditer(body))
    if len(matches) == 1:
        match = matches[0]
        _OWNED_POLICY_FRAMES.add(_body_sha(body[: match.start()] + body[match.end() :]))


def _minimal_policy_exterior(exterior: str) -> bool:
    """Classify a minimal explicit-policy source; never strip arbitrary prose."""
    if exterior.startswith("---\n"):
        end = exterior.find("\n---\n", 4)
        if end < 0:
            return False
        # The frontmatter is compiler identity, not a second policy store. Extra
        # custom metadata must migrate explicitly rather than disappear silently.
        import yaml

        try:
            header = yaml.safe_load(exterior[4:end])
        except yaml.YAMLError:
            return False
        if not isinstance(header, dict) or set(header) - {"name", "description"}:
            return False
        exterior = exterior[end + len("\n---\n") :]
    allowed = {TE_STAGED_COMPILE, "skill-miner.plan.v1", "## TE mining business policy"}
    return all(not line.strip() or line.strip() in allowed for line in exterior.splitlines())


def compiler_business_policy(base_body: str) -> dict:
    """Resolve a frozen explicit policy, or an exact known owned default body."""
    if not isinstance(base_body, str) or not base_body.strip():
        raise ValueError("The frozen base compiler is required")
    if not _OWNED_COMPILER_POLICIES:
        # The owned constructor registers exact historical bodies and presentation
        # frames. Loading it here also makes the auxiliary renderer standalone;
        # caller import order never determines whether an owned frozen body works.
        import_module(".ov_compile_mining", package=__package__)
    matches = list(_POLICY_BLOCK.finditer(base_body))
    markers = re.findall(r"(?m)^```te-mining-policy(?:\.[^\s`]*)?[^\n]*$", base_body)
    if not matches and not markers:
        owned = _OWNED_COMPILER_POLICIES.get(_body_sha(base_body))
        if owned is not None:
            return json.loads(json.dumps(owned, ensure_ascii=False))
        raise ValueError(
            "Custom staged compiler needs one explicit te-mining-policy.v1 block; "
            "move all business rules into common/stages or keep its existing non-staged compiler"
        )
    if len(matches) != 1 or len(markers) != 1:
        raise ValueError("Exactly one valid te-mining-policy.v1 fenced block is required")
    match = matches[0]
    exterior = base_body[: match.start()] + base_body[match.end() :]
    if _body_sha(exterior) not in _OWNED_POLICY_FRAMES and not _minimal_policy_exterior(exterior):
        raise ValueError(
            "Custom staged compiler contains unclassified rules outside te-mining-policy.v1; "
            "move every custom business rule into common/stages before migration"
        )
    try:
        policy = json.loads(match.group(1), object_pairs_hook=_unique_policy_keys)
    except (ValueError, TypeError) as exc:
        raise ValueError("Mining business policy must be valid JSON") from exc
    return _validate_mining_policy(policy)


def compiler_execution_guidance() -> str:
    """Describe existing OV operators; do not override runtime validation or execution."""
    return (
        COMPILER_EVIDENCE_GUIDANCE + CASE_BLUEPRINT + COMPILER_FINITE_PLAN + COMPILE_PLAN
        + COMPILE_TRANSFORM_SETTINGS + json.dumps(COMPILE_CONTRACT, ensure_ascii=False, indent=2) + "\n```\n"
    )


def multi_compile_contract() -> dict:
    """Only pre-existing OV transforms: one packet file produces one bounded output file."""
    return {
        "extract": {"instructions": UNUSED_EXTRACT_STAGE, "output": "records"},
        "synthesize": {
            "instructions": MULTI_EVIDENCE_GUIDANCE
            + COMPILE_STAGE_ASSIGNMENT
            + OUTPUT_LANGUAGE_GUIDANCE,
            "output": "files",
            "execution": "direct",
            "input_unit": "file",
        },
        "output_format": "files",
    }


def multi_compiler_execution_guidance() -> str:
    """Declare TE orchestration without requiring any OpenViking runtime extensions."""
    return (
        BOUNDED_ORCHESTRATION_GUIDANCE + TE_STAGED_COMPILE + STAGED_COMPILE_GUIDANCE
        + MULTI_EVIDENCE_GUIDANCE
        + "\n"
    )


def render_single_stage_compiler(base_body: str, stage: str, stage_instructions: str) -> str:
    """Render explicit policy and one stage through the existing public OV contract."""
    if not isinstance(stage, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", stage):
        raise ValueError("TE Compile stage must be a safe stage name")
    if not isinstance(stage_instructions, str) or not stage_instructions.strip():
        raise ValueError("Current stage instructions are required")
    policy = compiler_business_policy(base_body)
    contract = multi_compile_contract()
    contract["synthesize"]["instructions"] += (
        "\n\nAuthoritative mining business policy ("
        + MINING_POLICY_SCHEMA
        + "):\n"
        + policy["common"]
        + ("\n\nCustom policy for this stage:\n" + policy["stages"][stage] if stage in policy["stages"] else "")
        + "\n\nCurrent stage: " + stage + ".\n"
        + stage_instructions
        + SINGLE_STAGE_OUTPUT_RULES
    )
    return (
        "---\nname: skill-miner-te-"
        + stage.replace("_", "-")
        + SINGLE_STAGE_ASSIGNMENT + MULTI_COMPILE_PLAN + "\n```\n\n"
        "```json\n" + json.dumps(contract, ensure_ascii=False, indent=2) + "\n```\n"
    )


def stage_compiler_body(base_body: str, stage: str) -> str:
    """Build a fresh child; callers keep previously frozen child packages unchanged."""
    stage = {"extract": "index", "section": "skill_section"}.get(stage, stage)
    if stage not in STAGE_RULES:
        raise ValueError(f"Unknown TE Compile stage: {stage}")
    rules = STAGE_RULES[stage]
    if stage == "case":
        rules += (
            DEFERRED_CASE_RULE
        )
    return render_single_stage_compiler(base_body, stage, rules)


def render_stage_batch_compiler(
    base_body: str, stage: str, max_packets: int = MAX_FILE_MAP_PACKETS, *, integrated_body: bool = False,
    body_patch: bool = False,
    body_insert: bool = False,
) -> str:
    """Batch independent artifacts with the same public file Map and Finalize plan."""
    if not isinstance(stage, str) or stage not in {"skill_section", "evaluation"}:
        raise ValueError("Artifact batches support Skill sections and evaluation only")
    if type(max_packets) is not int or not 1 <= max_packets <= MAX_FILE_MAP_PACKETS:
        raise ValueError("A TE artifact Compile batch supports one to eight packet files")
    policy = compiler_business_policy(base_body)
    rules = STAGE_RULES[stage]
    if integrated_body and stage == "skill_section":
        rules = INCREMENTAL_BODY_RULE
    if body_insert and stage == "skill_section":
        rules = BODY_INSERT_RULE + BODY_INSERT_FALLBACK + rules
    if body_patch and stage == "skill_section":
        rules = ADDITIVE_BODY_PATCH_RULE
    contract = multi_compile_contract()
    instructions = contract["synthesize"]["instructions"].replace(
        BOUNDED_PACKET_INTRO,
        STAGE_BATCH_INPUT_TEMPLATE.format(max_packets=max_packets),
        1,
    )
    contract["synthesize"]["instructions"] = (
        instructions
        + "\n\nAuthoritative mining business policy (" + MINING_POLICY_SCHEMA + "):\n"
        + policy["common"]
        + ("\n\nCustom policy for this stage:\n" + policy["stages"][stage] if stage in policy["stages"] else "")
        + "\n\nCurrent per-file stage: " + stage + ".\n" + rules
        + STAGE_BATCH_OUTPUT_RULES
    )
    return (
        "---\nname: skill-miner-te-" + stage.replace("_", "-")
        + STAGE_BATCH_ASSIGNMENT_TEMPLATE.format(max_packets=max_packets) + MULTI_COMPILE_PLAN + "\n```\n\n"
        "```json\n" + json.dumps(contract, ensure_ascii=False, indent=2) + "\n```\n"
    )


def render_case_batch_compiler(base_body: str, max_packets: int = MAX_FILE_MAP_PACKETS, *,
                               source_bound_context: bool = False) -> str:
    """Keep each original public OV file-Map assignment independent of its siblings."""
    if type(max_packets) is not int or not 1 <= max_packets <= MAX_FILE_MAP_PACKETS:
        raise ValueError("A TE case Compile batch supports one to eight packet files")
    policy = compiler_business_policy(base_body)
    case_rules = STAGE_RULES["case"]
    if source_bound_context:
        from .case_context import source_bound_case_rules

        case_rules = source_bound_case_rules(case_rules)
    contract = multi_compile_contract()
    original_intro = BOUNDED_PACKET_INTRO
    batch_intro = (
        CASE_BATCH_INPUT_TEMPLATE.format(max_packets=max_packets)
    )
    # Change only this owned renderer's transport wording. The shared guidance,
    # parent compiler, existing per-stage renderer and frozen jobs stay unchanged.
    contract["synthesize"]["instructions"] = contract["synthesize"]["instructions"].replace(
        original_intro, batch_intro, 1
    )
    custom = "".join(
        "\n\nCustom policy for " + key + ":\n" + policy["stages"][key]
        for key in ("case", "case_batch") if key in policy["stages"]
    )
    contract["synthesize"]["instructions"] += (
        "\n\nAuthoritative mining business policy (" + MINING_POLICY_SCHEMA + "):\n"
        + policy["common"] + custom
        + "\n\nCurrent per-file stage: case.\n" + case_rules
        + CASE_BATCH_DEFERRED_RULE
        + CASE_BATCH_OUTPUT_RULES
    )
    return (
        CASE_BATCH_ASSIGNMENT_TEMPLATE.format(max_packets=max_packets) + MULTI_COMPILE_PLAN + "\n```\n\n"
        "```json\n" + json.dumps(contract, ensure_ascii=False, indent=2) + "\n```\n"
    )


def render_refinement_plan_compiler(base_body: str) -> str:
    """Render a future R2 selection protocol without changing any frozen compiler."""
    policy = compiler_business_policy(base_body)
    refinement_policy = (
        "Custom policy for selection_refinement:\n" + policy["stages"]["selection_refinement"] + "\n\n"
        if "selection_refinement" in policy["stages"] else ""
    )
    rules = (
        REFINEMENT_PLAN_RULES
    )
    # The existing renderer supplies common policy and the plan stage's explicit
    # custom policy exactly once. Refinement policy remains complete, without copying
    # the old v2 transport contract into this future-only protocol.
    return render_single_stage_compiler(base_body, "plan", refinement_policy + rules)


def _efficient_workflow_guidance() -> str:
    return WORKFLOW_PLANNING_RULE


def render_extract_batch_compiler(base_body: str, max_packets: int = MAX_FILE_MAP_PACKETS) -> str:
    """Fresh routing indexes through unchanged public file Map/Finalize, never whole-corpus Reduce."""
    if type(max_packets) is not int or not 1 <= max_packets <= MAX_FILE_MAP_PACKETS:
        raise ValueError("An extract batch supports one to eight independent source packets")
    policy = compiler_business_policy(base_body)
    contract = multi_compile_contract()
    contract["synthesize"]["instructions"] = contract["synthesize"]["instructions"].replace(
        BOUNDED_PACKET_INTRO,
        EXTRACT_BATCH_INPUT_TEMPLATE.format(max_packets=max_packets),
        1,
    )
    custom = "".join(
        "\n\nCustom policy for " + key + ":\n" + policy["stages"][key]
        for key in ("index", "extract", "extract_batch") if key in policy["stages"]
    )
    contract["synthesize"]["instructions"] += (
        "\n\nAuthoritative mining business policy (" + MINING_POLICY_SCHEMA + "):\n"
        + policy["common"] + custom
        + "\n\nCurrent per-file stage: extract.\n" + EXTRACT_ROUTING_RULES_V2
        + EXTRACT_BATCH_OUTPUT_RULES
    )
    return (
        EXTRACT_BATCH_ASSIGNMENT_TEMPLATE.format(max_packets=max_packets) + MULTI_COMPILE_PLAN + "\n```\n\n"
        "```json\n" + json.dumps(contract, ensure_ascii=False, indent=2) + "\n```\n"
    )


def render_efficient_stage_compiler(base_body: str, stage: str, *, refinement: bool = False) -> str:
    """Add fresh workflow rules to an owned stage rendering without changing legacy renderers."""
    if stage in {"extract", "index"}:
        return render_extract_batch_compiler(base_body)
    if stage not in {"merge_index", "plan", "skill_section", "evaluation", "case"}:
        raise ValueError("Unsupported efficient mining stage")
    if refinement and stage != "plan":
        raise ValueError("Business metadata refinement belongs to the plan stage")
    rendered = render_refinement_plan_compiler(base_body) if refinement else stage_compiler_body(base_body, stage)
    marker = "```json\n"
    start = rendered.rfind(marker) + len(marker)
    end = rendered.index("\n```", start)
    contract = json.loads(rendered[start:end])
    if stage in {"merge_index", "plan"}:
        contract["synthesize"]["instructions"] += (
            "\n\nFresh workflow and source-scope policy:\n" + _efficient_workflow_guidance()
        )
    return rendered[:start] + json.dumps(contract, ensure_ascii=False, indent=2) + rendered[end:]


def render_merge_batch_compiler(base_body: str, max_packets: int = MAX_FILE_MAP_PACKETS) -> str:
    """Plan independently bounded method windows without changing selection's serial authority."""
    if type(max_packets) is not int or not 1 <= max_packets <= MAX_FILE_MAP_PACKETS:
        raise ValueError("A merge batch supports one to eight independent method packets")
    policy = compiler_business_policy(base_body)
    contract = multi_compile_contract()
    contract["synthesize"]["instructions"] = contract["synthesize"]["instructions"].replace(
        BOUNDED_PACKET_INTRO,
        MERGE_BATCH_INPUT_TEMPLATE.format(max_packets=max_packets),
        1,
    )
    custom = "".join("\n\nCustom policy for " + key + ":\n" + policy["stages"][key]
                     for key in ("merge_index", "merge_batch") if key in policy["stages"])
    contract["synthesize"]["instructions"] += (
        "\n\nAuthoritative mining business policy (" + MINING_POLICY_SCHEMA + "):\n"
        + policy["common"] + custom
        + "\n\nCurrent per-file stage: merge_index.\n" + STAGE_RULES["merge_index"]
        + "\n\n" + _efficient_workflow_guidance()
        + MERGE_BATCH_OUTPUT_RULES
    )
    return (
        MERGE_BATCH_ASSIGNMENT_TEMPLATE.format(max_packets=max_packets) + MULTI_COMPILE_PLAN + "\n```\n\n"
        "```json\n" + json.dumps(contract, ensure_ascii=False, indent=2) + "\n```\n"
    )
