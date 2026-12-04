# ruff: noqa: F401
from __future__ import annotations

from teamEvolver.prompts.mining.common import BOUNDED_PACKET_INTRO
from teamEvolver.prompts.mining.rendering import (
    ALIAS_WORKFLOW_RULE,
    DIRECT_WORKFLOW_REFINEMENT_RULE,
    EXACT_EXTRACT_ASSIGNMENT_TEMPLATE,
    EXACT_EXTRACT_INPUT_TEMPLATE,
    EXACT_EXTRACT_OUTPUT_RULE,
)
from teamEvolver.prompts.mining.workflow import (
    COMPACT_PLAN_RULES,
    COMPACT_REFINEMENT_RULES,
    DIRECT_SELECTION_RECOVERY_RULES,
    DIRECT_WORKFLOW_RULES,
    EXTRACT_ROUTING_RULES_V3,
    INPUT_CLARITY_EXTRACT_GUIDANCE_TEMPLATE,
    LOCAL_SELECTION_CONTRACT_GUIDANCE_TEMPLATE,
    WORKFLOW_IDENTITY_RULES,
)

from .compile_strategy_base import (
    _OWNED_COMPILER_POLICIES,
    _OWNED_POLICY_FRAMES,
    _POLICY_BLOCK,
    CASE_BLUEPRINT,
    COMPILE_CONTRACT,
    COMPILE_PLAN,
    DEFAULT_MINING_POLICY,
    EXTRACT_ROUTING_RULES_V2,
    MAX_FILE_MAP_PACKETS,
    MINING_POLICY_SCHEMA,
    MULTI_COMPILE_PLAN,
    MULTI_EVIDENCE_GUIDANCE,
    OUTPUT_LANGUAGE_GUIDANCE,
    STAGE_RULES,
    TE_STAGED_COMPILE,
    _body_sha,
    _efficient_workflow_guidance,
    _minimal_policy_exterior,
    _unique_policy_keys,
    _validate_mining_policy,
    compiler_business_policy,
    compiler_execution_guidance,
    hashlib,
    import_module,
    json,
    mining_policy_block,
    multi_compile_contract,
    multi_compiler_execution_guidance,
    re,
    register_owned_compiler_policy,
    render_case_batch_compiler,
    render_efficient_stage_compiler,
    render_extract_batch_compiler,
    render_merge_batch_compiler,
    render_refinement_plan_compiler,
    render_single_stage_compiler,
    render_stage_batch_compiler,
    stage_compiler_body,
)

DIRECT_WORKFLOW_PROTOCOL = "te-direct-workflow-planning.v1"


def render_direct_workflow_compiler(base_body: str, *, refinement: bool = False) -> str:
    """Plan fresh catalog windows directly through the unchanged public file Map/Finalize contract."""
    if type(refinement) is not bool:
        raise ValueError("Direct workflow refinement must be a boolean")
    policy = compiler_business_policy(base_body)
    # Direct planning replaces the intermediate merge stage. Retain its explicit
    # business constraints, while leaving every legacy renderer and frozen body intact.
    keys = ("merge_index", "merge_batch", "direct_workflow")
    if refinement:
        keys += ("selection_refinement",)
    inherited = "".join(
        "Inherited custom policy for " + key + ":\n" + policy["stages"][key] + "\n\n"
        for key in keys if key in policy["stages"]
    )
    refinement_rules = (
        DIRECT_WORKFLOW_REFINEMENT_RULE
    ) if refinement else ""
    # The plan renderer supplies its common and plan policy exactly once. This
    # fresh-only child has no old selection or intermediate merge transport rules.
    return render_single_stage_compiler(base_body, "plan", inherited + DIRECT_WORKFLOW_RULES + refinement_rules)


def render_extract_batch_compiler_v3(base_body: str, max_packets: int = MAX_FILE_MAP_PACKETS) -> str:
    """Use local workflow and constraint extraction only for freshly gated source-scope v3 jobs."""
    if type(max_packets) is not int or not 1 <= max_packets <= MAX_FILE_MAP_PACKETS:
        raise ValueError("An extract batch supports one to eight independent source packets")
    policy = compiler_business_policy(base_body)
    contract = multi_compile_contract()
    contract["synthesize"]["instructions"] = contract["synthesize"]["instructions"].replace(
        BOUNDED_PACKET_INTRO,
        EXACT_EXTRACT_INPUT_TEMPLATE.format(max_packets=max_packets),
        1,
    )
    custom = "".join(
        "\n\nCustom policy for " + key + ":\n" + policy["stages"][key]
        for key in ("index", "extract", "extract_batch") if key in policy["stages"]
    )
    contract["synthesize"]["instructions"] += (
        "\n\nAuthoritative mining business policy (" + MINING_POLICY_SCHEMA + "):\n"
        + policy["common"] + custom
        + "\n\nCurrent per-file stage: extract.\n" + EXTRACT_ROUTING_RULES_V3
        + EXACT_EXTRACT_OUTPUT_RULE
    )
    return (
        EXACT_EXTRACT_ASSIGNMENT_TEMPLATE.format(max_packets=max_packets) + MULTI_COMPILE_PLAN + "\n```\n\n"
        "```json\n" + json.dumps(contract, ensure_ascii=False, indent=2) + "\n```\n"
    )


def render_workflow_identity_compiler(base_body: str) -> str:
    """Review fresh groups.v2 with an explicit existing survivor; old GROUP_RULE stays unchanged."""
    return render_single_stage_compiler(base_body, "identity_group", WORKFLOW_IDENTITY_RULES)


def render_recovery_workflow_compiler(base_body: str, *, refinement: bool = False) -> str:
    """Add fresh recovery guidance without changing the existing direct renderer or its defaults."""
    rendered = render_direct_workflow_compiler(base_body, refinement=refinement)
    marker = "```json\n"
    start = rendered.rfind(marker) + len(marker)
    end = rendered.index("\n```", start)
    contract = json.loads(rendered[start:end])
    contract["synthesize"]["instructions"] += "\n\n" + DIRECT_SELECTION_RECOVERY_RULES
    return rendered[:start] + json.dumps(contract, ensure_ascii=False, indent=2) + rendered[end:]


LOCAL_SELECTION_CONTRACT_EXAMPLE = json.dumps({
    "schema_version": "skill-miner.selection.v2",
    "input_ids": ["<exact assigned control unit ID>"],
    "skills": [
        {"name": "<new-safe-kebab-name>", "task": "<supported complete task>",
         "trigger": "<supported applicability>", "inputs": ["<required runtime input>"],
         "outputs": ["<terminal result>"], "boundary": "<supported conditions and limits>",
         "rationale": "<source-supported selection reason>", "derived_from": ["<assigned item ID A>"]},
        {"reuse_candidate_id": "<exact assigned known candidate ID>",
         "reason": "<why this method belongs to that same complete workflow>",
         "derived_from": ["<assigned item ID B>"]},
    ],
    "knowledge": [], "deferred": [], "resolved": [],
}, ensure_ascii=False, separators=(",", ":"))


LOCAL_SELECTION_CONTRACT_GUIDANCE = LOCAL_SELECTION_CONTRACT_GUIDANCE_TEMPLATE.replace(
    "{example}", LOCAL_SELECTION_CONTRACT_EXAMPLE,
)
LOCAL_SELECTION_CONTRACT_EXAMPLE_V3 = LOCAL_SELECTION_CONTRACT_EXAMPLE.replace(
    '"skill-miner.selection.v2"', '"skill-miner.selection.v3"',
)
LOCAL_SELECTION_CONTRACT_GUIDANCE_V3 = LOCAL_SELECTION_CONTRACT_GUIDANCE.replace(
    LOCAL_SELECTION_CONTRACT_EXAMPLE, LOCAL_SELECTION_CONTRACT_EXAMPLE_V3,
).replace("Shape-only v2 example", "Shape-only v3 example").replace("this v2 example", "this v3 example")


INPUT_CLARITY_INDEX_EXAMPLE = json.dumps({
    "schema_version": "skill-miner.index.v2", "input_ids": [
        "<exact TE packet.input_ids entry A>", "<exact TE packet.input_ids entry B>",
        "<exact TE packet.input_ids entry C>",
    ],
    "methods": [{"task": "<supported method>", "boundary": "<supported applicability and limits>",
                 "source_refs": ["<exact supporting allowed handle A>"]}],
    "facts": [{"text": "<supported fact>", "source_refs": ["<exact supporting allowed handle B>"]}],
    "deferred": [{"reason": "<genuine execution gap in assigned Evidence>",
                  "source_refs": ["<exact supporting allowed handle C>"]}],
    "context_refs": [], "context_uncertain": False,
}, ensure_ascii=False, separators=(",", ":"))

INPUT_CLARITY_EXTRACT_GUIDANCE = INPUT_CLARITY_EXTRACT_GUIDANCE_TEMPLATE.replace(
    "{example}", INPUT_CLARITY_INDEX_EXAMPLE,
)


def _append_fresh_synthesize_guidance(rendered: str, instructions: str) -> str:
    marker = "```json\n"
    start = rendered.rfind(marker) + len(marker)
    end = rendered.index("\n```", start)
    contract = json.loads(rendered[start:end])
    contract["synthesize"]["instructions"] += "\n\n" + instructions
    return rendered[:start] + json.dumps(contract, ensure_ascii=False, indent=2) + rendered[end:]


def render_local_recovery_workflow_compiler(base_body: str, *, refinement: bool = False) -> str:
    """Clarify fresh selection shape while retaining the existing strict planning protocol."""
    return _append_fresh_synthesize_guidance(
        render_recovery_workflow_compiler(base_body, refinement=refinement),
        LOCAL_SELECTION_CONTRACT_GUIDANCE_V3 if refinement else LOCAL_SELECTION_CONTRACT_GUIDANCE,
    )


def render_input_clarity_extract_batch_compiler_v3(base_body: str) -> str:
    """Locate supplied inputs for fresh jobs without rewriting existing extract compiler bodies."""
    return _append_fresh_synthesize_guidance(
        render_extract_batch_compiler_v3(base_body), INPUT_CLARITY_EXTRACT_GUIDANCE,
    )


def render_aliased_workflow_compiler(base_body: str, *, refinement: bool = False) -> str:
    """Use frozen packet-local handles without changing canonical host identities."""
    return _append_fresh_synthesize_guidance(
        render_local_recovery_workflow_compiler(base_body, refinement=refinement),
        ALIAS_WORKFLOW_RULE,
    )


def render_compact_aliased_workflow_compiler(base_body: str, *, refinement: bool = False) -> str:
    """Future fresh-only helper. Existing renderer implementations/bodies are unchanged."""
    if type(refinement) is not bool:
        raise ValueError("Refinement must be a boolean")
    policy = compiler_business_policy(base_body)
    stages = ("merge_index", "merge_batch", "direct_workflow")
    if refinement:
        stages += ("selection_refinement",)
    inherited = "".join(
        "Inherited custom policy for " + key + ":\n" + policy["stages"][key] + "\n\n"
        for key in stages
        if key in policy["stages"]
    )
    # render_single_stage_compiler appends common + custom plan byte-for-byte exactly once.
    # Only owned default formatting guidance is replaced; no replace() touches user policy.
    return render_single_stage_compiler(
        base_body, "plan", inherited + COMPACT_PLAN_RULES + (COMPACT_REFINEMENT_RULES if refinement else "")
    )
