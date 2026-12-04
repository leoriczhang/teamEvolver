"""Built-in prompt text and templates."""


# 场景与覆盖偏好
CASE_NARRATIVE_RULE = (
    'Bind actors, roles, amounts and preferences to one original scenario; never merge customer facts '
    'across method/context inputs. Context adds no goal outside candidate boundaries. Keep '
    'query/materials/checks consistent. Prior generated text/feedback confirms no facts; unknowns stay '
    'unknown. Fingerprints are opaque dedup metadata.'
)

CASE_COVERAGE_RULE = (
    'coverage_dimension is a preference, never a required domain condition. If an '
    'exception/refusal/numerical preference lacks support, choose another distinct scenario within the '
    "method's trigger/outcome using documented inputs, decisions or verification paths. Do not defer "
    'merely because the preferred dimension is absent. Defer only if no valid distinct in-boundary '
    'scenario with the required source-grounded checks is supported; never invent conditions or pad '
    'checks.'
)

CASE_BATCH_TRANSPORT_RULE = (
    'Map each input file as one independent Case packet; emit exactly its packet.output_path with one '
    "complete Case JSON. Do not combine packets, generate a whole dataset, or cite another packet's "
    'Evidence. Finalize all individual files. '
)

CASE_PACKET_EVIDENCE_RULE = (
    "Only this packet's exact original Evidence may support this Case. Other packets are separate "
    'assignments. Missing runtime inputs are not missing business rules.'
)

# 批量用例的输入、延后与输出
CASE_GROUP_INPUT_TEMPLATE = (
    'One Compile has one to {max_packets} TE-owned bounded packet files. With input_unit=file, each '
    "Map reads only its own packet's supplied native ranges and generates only its Case group."
)

CASE_GROUP_DEFERRED_RULE = (
    ' Each deferred assignment row has exactly case_id, reason (nonempty text, at most 2000 '
    'characters) and source_refs (a nonempty list of unique exact assigned original URIs). Use it only '
    'for unsupported scenarios, never padding.'
)

CASE_GROUP_ENVELOPE_RULE = (
    """

Authoritative fresh Case group envelope: exactly schema_version, cases, deferred. schema_version is 'skill-miner.case-group.v1'; cases is a list of complete canonical Case objects; deferred is a list of exact {case_id,reason,source_refs} rows. Each assigned case_id appears exactly once in one of those lists, with no unassigned IDs. There are one to four assignments in derived_controls.cases. Do not share a query or Checklist between assignments or pad the count. Each Case may cite ONLY that assignment's allowed_source_refs and use ONLY its input_ids from this packet's supplied original Evidence. The union of packet Evidence is not permission to use another assignment's sources. Preserve every assignment's own coverage_dimension. Compare queries within this group and against previous_queries; changing an ID is not a distinct scenario. The complete group content is at most 49024 characters, and each Case JSON still at most 12000. If the complete group cannot fit, return only the explicit capacity object with exactly schema_version='skill-miner.case-group-capacity.v1', case_ids (all assigned IDs exactly once), source_refs (the exact union of assigned original URIs) and reason (nonempty, at most 1000 characters). Capacity is allowed only for multiple assignments; do not call a format problem a missing-Evidence gap. TE will split only the affected group. All schemas are inline contracts, not relative skill resources. Packet text is already supplied in native inputs[].payload.text; do not re-read packet/schema resources. Emit one FileResponse file at packet.output_path, whose content is the group JSON string. FileResponse.inputs uses only this file job's supplied native range IDs; inner Case provenance uses only each assignment's original source URIs. Native completion may be partial; TE validates and commits each Case separately."""
)

CASE_GROUP_ASSIGNMENT_TEMPLATE = (
    """---
name: skill-miner-te-case-groups
description: Produce bounded groups of independently validated TE Cases through file Map and Finalize.
---

# Independent TE Case groups

This Compile reads at most {max_packets} packet files. Each file Map reads only its own supplied packet and emits only packet.output_path. Each inner Case retains its own exact source assignment. The synthesize instructions contain the complete business policy and Case contract. This compiler has no auxiliary resources or scripts. Use only this existing public OV plan.

```python
"""
)

CASE_GROUP_TRANSPORT_RULE = (
    'Map each packet file independently to its own output_path containing one bounded Case group. '
    "Honor each assignment's own original Evidence whitelist; never use another assignment's sources. "
    'Finalize the separate files. '
)


CASE_PREVIOUS_QUERY_RULE = (
    ' Whole previous queries stay local; the host rejects exact duplicates. Renaming actors or IDs is '
    'not a distinct scenario. '
)


CASE_ACTOR_IDENTITY_RULE = (
    'Do not give unnamed executors a customer name/alias. Keep source role mappings; an unknown '
    'identity stays unknown.'
)


# 版本化正文的替换锚点
CASE_COVERAGE_ANCHOR = 'Use derived_controls.coverage_dimension'


CASE_CANDIDATE_ANCHOR = 'The assigned derived_controls.candidate'


CASE_NARRATIVE_ANCHOR = 'Example names and amounts are scenario inputs, not universal rules.'


CASE_GROUP_REPLACEMENTS = {
    'Return only the current complete canonical case JSON, never a dataset or sibling cases.': (
        "Return one bounded group containing only this packet's assigned complete canonical Cases."
    ),
    'assigned case_id and skill_name from controls;': (
        'derived_controls.cases[i].case_id and the shared derived_controls.skill_name;'
    ),
    'derived_controls.coverage_dimension': "each assignment's coverage_dimension",
}


CASE_GROUP_EVIDENCE_ANCHOR = 'original source_uri values from THIS raw Evidence group.'


CASE_GROUP_EVIDENCE_REPLACEMENT = "original source_uri values from THIS Case assignment's own raw Evidence, not the packet union."


CASE_GROUP_DEFERRED_ANCHOR = 'return the explicit deferred object instead.'


CASE_GROUP_DEFERRED_REPLACEMENT = "place that Case's exact deferred row in the envelope's deferred array instead."


CASE_GROUP_COVERAGE_ANCHOR = "Preserve every assignment's own coverage_dimension."


CASE_GROUP_COVERAGE_REPLACEMENT = "Retain each assignment's coverage preference; it is not a required domain condition."


CASE_GROUP_DEDUP_ANCHOR = 'Compare queries within this group and against previous_queries;'


CASE_GROUP_DEDUP_REPLACEMENT = 'Compare queries within this group; the host checks whole previous queries locally;'
