"""Built-in prompt text and templates."""


# 身份分区与分组
LEGACY_PARTITION_RULE = """Compare the complete assigned Candidate identity collection in ONE bounded partition.
Return exactly {"schema_version":"skill-miner.identity-groups.v2","candidate_ids":[all assigned IDs],
"groups":[{"candidate_ids":[known IDs],"survivor_candidate_id":"one exact ID in this group",
"reason":"nonempty concise reason, at most 160 characters"}]}.
There are at most 32 identities. Every assigned identity appears exactly once across the groups;
include singleton groups. Emit the complete JSON via the output tool, without prose, analysis or repeated
pair-by-pair explanations. The entire JSON must fit 12000 characters. Never invent, rewrite or rename
Candidate metadata. Choose an EXISTING complete workflow as the survivor, including when its parent
identity occurs later. Preserve the smallest authority_priority whenever a prior authority is present.
Different prior authorities remain separate. Candidate metadata is identity context, NOT factual Evidence.
Merge variations when they implement the same independently executable purpose and terminal result;
channels, personas, examples and conditional branches can be parameters. Also merge a narrower Candidate
when it is only a substep of a supplied broader phase workflow and has no distinct trigger/output requiring
independent invocation. In that case nominate the existing broader workflow as survivor if its canonical
fields already cover every member. Examples include a single introduction, technique, data field or handoff
step already contained in a complete role-play phase. Preserve necessary inputs, terminal outputs, mandatory
applicability boundaries and all source-backed branches. Keep independent lifecycle phases, user goals and
normative boundaries separate. A shared source, word, audience, number or supporting substep alone does not
establish that relationship. Do not hide a distinct purpose under a narrower survivor or invent a broad parent
that is absent from the supplied identities. When the metadata does not establish coverage and equivalence,
retain singleton groups and record the exact distinction. A local batch is not the whole corpus. Do not claim
unavailable Evidence or missing business rules from this metadata. The host preserves canonical business fields,
full original scopes, previous Case IDs and merge audit.
"""

PARTITION_RULE = """Compare the complete assigned Candidate identity collection in ONE bounded partition.
Return exactly {"schema_version":"skill-miner.identity-groups.v2","candidate_ids":[all assigned IDs],
"groups":[{"candidate_ids":[known IDs],"survivor_candidate_id":"one exact ID in this group",
"reason":"nonempty concise reason, at most 160 characters"}]}.
There are at most 32 identities. Every assigned identity appears exactly once; include singleton groups. Emit the
complete JSON without prose, analysis or pair-by-pair explanations; the entire JSON must fit 12000 characters.
Never invent or rewrite Candidate metadata. Choose an EXISTING complete workflow as survivor. An authority_priority
starting with 0 denotes a reviewed prior identity: preserve it and keep different prior authorities separate. A value
starting with 1 is a fresh proposal, not an authority; its ordinal must not favor an earlier narrower workflow over
a later complete workflow. Candidate metadata is identity context, not factual
Evidence. Compare EVERY assigned identity with EVERY other assigned identity before deciding groups. Separately
planned rows are not presumed independent. Check same-journey pairs, subset containment, duplicate terminal results,
and introductions, collections, referrals, handoffs or closing actions already included in a broader phase. Merge
variations with the same purpose and terminal result; channels, personas, examples and branches are parameters.
Merge a narrower Candidate into a supplied broader phase when it has no distinct source-supported trigger,
independently needed terminal result AND procedure reusable without the parent. Select the most complete existing
workflow as survivor when its canonical fields cover every member; preserve all source-backed ranges. A singleton is
allowed only after the pairwise audit establishes a concrete distinction in trigger, standalone terminal result,
independent reuse or mandatory applicability boundary. Its reason must name the closest overlapping Candidate and
state that distinction; a generic claim such as "独立工作流" is insufficient. Keep truly different lifecycle phases,
goals and normative boundaries separate. Shared source, topic, audience or tool alone is insufficient. Do not invent
a standalone use from a narrower trigger: a condition arising inside a parent phase, or an output filling one of its
fields, is a branch unless the supplied metadata establishes independent use outside that phase and a needed result
not already covered by it. Different levels of detail do not establish different terminal results. Do not invent
a parent, expand a narrow survivor, or hide a distinct purpose. If coverage is clear, merge despite different headings
or wording; if still unclear after comparison, name the exact uncertainty in the singleton reason. Preserve all
original scopes and previous Case IDs. A local batch is not the whole corpus; do not claim unavailable Evidence.
"""

GROUP_RULE = """Only compare the supplied known Candidate identities. Candidate metadata is NOT factual Evidence.
Return exactly {"schema_version":"skill-miner.identity-groups.v1","candidate_ids":[all assigned IDs],
"groups":[{"candidate_ids":[known IDs],"reason":"nonempty reason"}]}.
Groups must be a complete disjoint partition, including singleton groups. Merge only identities that represent
one complete independently usable workflow with equivalent purpose, trigger, required inputs, intended output and
boundary. Also merge a narrower Candidate when it is only a substep of a supplied broader phase workflow and does
not have a distinct trigger/output that requires independent invocation; nominate the broader Candidate as the
survivor when its existing canonical fields already cover all members. Typical consolidation includes an intro,
one sales technique, one data field, or one handoff substep already inside a complete role-play phase. Do not merge
independent lifecycle phases, different user goals or conflicting normative boundaries. A common source, product,
business number or formula alone does not justify merging. When uncertain keep singleton groups and record the
specific distinction. Do not output new identities, business fields, rules or numerical values. The host preserves
the nominated survivor's canonical metadata and exact previous Case IDs; it unions only the original source scopes.
"""

# 身份归并及返回规则
IDENTITY_CONSOLIDATION_RULE = (
    """
Consolidation policy te-candidate-consolidation.v1. Preserve every accepted refinement as a source-supported parent branch. Different wording is not a conflict. Keep genuine incompatible normative boundaries separate; never merge only to reach a count."""
)

CONSOLIDATION_CONTROLS_RULE = (
    'Keep one complete parent method; preserve every source-supported member condition and branch at '
    'its owning step. Components are identity context, not factual Evidence. Do not concatenate '
    'duplicate workflows, discard a refinement or invent an independent child goal.'
)

MERGE_PACKET_DISPOSITION_RULE = (
    'Only assigned items may be consumed. Every assigned method needs exactly one disposition; do not '
    "consume a sibling packet's IDs. Methods remain planning context, not Evidence."
)

MERGE_MAP_OUTPUT_RULE = (
    'Each file Map processes only its own bounded merge_index packet and emits that '
    'packet.output_path. Preserve all assigned method IDs exactly once. Never combine sibling windows '
    'or output paths. FileResponse.inputs contains only native IDs supplied to that file Map; TE '
    "planning IDs belong in the content's derived_from. Native completed is not proof of complete "
    'independent outputs. '
)
