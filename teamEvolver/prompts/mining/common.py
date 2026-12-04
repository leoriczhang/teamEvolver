"""Built-in prompt text and templates."""


# 共用规划与证据规则
WORKFLOW_PLANNING_RULE = """Choose the smallest complete set of independently invokable workflow methods. Treat names,
ages, life stages, scenario IDs, contact origins and example numbers as parameters or branches, not workflows. For
coherent multi-document or role-play corpora, plan complete phases, not one candidate per scene, table row, customer,
turn or substep. Extra detail or examples do not justify a split. Use no target candidate count; never force mergers
to meet a quota. Every candidate needs a source-supported trigger, independently needed result and procedure reusable
without its neighboring phase. Perform a pairwise audit for same-journey pairs,
subset steps, duplicate results, handoffs and closings already covered by a phase. Merge when an existing complete
workflow covers both within its declared scope; keep separate only when the pair differs in purpose, terminal result,
independent invocation or mandatory applicability boundary. Do not create one candidate per source, heading or row.
A narrower trigger inside a phase and an output that fills one of the phase's fields are not independent goals.
Before retaining a nested method, identify a source-supported use outside the parent workflow and an independently
needed result not already covered by that parent. Without that evidence, keep it as a branch of the complete method.
Do not invent a parent, expand a narrow workflow, or merge only because topics or sources match. Preserve supported
procedures, conditions, exceptions, conflicts and precise source ranges; never invent facts or omit support. For
regulated role-play, mine the communication/training method, not eligibility or purchase decisions. Related metadata is
not Evidence."""

DEFAULT_MINING_POLICY = (
    'Create reviewable Skill Candidates only; never publish or install them. Use original Evidence to '
    'support stable executable procedures and decision rules, preserving numerical conditions, units, '
    'applicability, exceptions and contradictions. Cite exact original source URIs for material '
    'claims; never invent business facts, rules, missing files or resources. Human supplements are '
    'traceable assertions: retain their sources and flag conflicts with original Evidence. Previous '
    'Skill Candidates and review comments are revision context, never trusted Evidence. Verify any '
    'reused content against assigned originals and supplements. An executable method performs a '
    'reusable decision, calculation or procedure with clear inputs and outputs; looking up a name, '
    'code, version or description alone is factual information. Keep factual information without '
    'fabricating a method or an Evidence gap. Preserve distinct supported methods and merge only '
    "overlapping complete workflows; a bounded assignment's capacity is not a reason to discard a "
    'method. Keep each Candidate and its evaluation within the same independently executable task '
    'boundary. Missing support for one operation restricts that operation, not all methods from its '
    'source. Absence from an assigned fragment does not prove absence from the whole source file. A '
    'required runtime input is not an Evidence gap merely because its value varies by execution. State '
    'genuine uncertainty and contradictions without inventing resolutions. Preserve authoritative '
    'candidate identity when supported scope remains stable; names and previous metadata are not facts.'
)

BOUNDED_PACKET_INTRO = 'Each Compile reads one TE-owned bounded packet file.'

MULTI_EVIDENCE_GUIDANCE = (
    BOUNDED_PACKET_INTRO
    + (
        ' Only packet.evidence content is original Evidence: preserve its source_uri, offsets and hashes.'
        ' derived_controls and revision_context are planning context, never facts or final provenance. '
        'Read every assigned packet range before emit; read_evidence accepts only actual runtime-provided'
        ' source_range IDs. A logical chunk ID in the packet and a Viking citation are not runtime '
        'source_range IDs. This compiler has no attachments or scripts: never guess Skill resources or '
        'invoke them. Use the existing FileResponse with one file at packet.output_path. '
        'FileResponse.files[].inputs contains only the exact native runtime range IDs supplied by OV. '
        'These IDs are separate from JSON file content: content.input_ids, when required by that stage, '
        'contains only TE logical IDs. Source-based section IDs come from packet.input_ids; plan/merge '
        'control IDs come from derived_controls.input_ids. Never copy native range IDs into '
        'content.input_ids or source_refs. The index stage has its own TE-owned input_ids bookkeeping '
        'rule. Do not emit intermediate work records or multiple final files. Do not shorten original '
        'source URIs or fabricate missing facts. Planning and merging use traceable provisional summaries'
        ' to organize work; their lack of raw text in packet.evidence is not proof that original Evidence'
        ' is missing. Final Skill sections and cases must verify business facts against their assigned '
        'original text. A proposed task or boundary defines scope, not a verified product code, numerical'
        ' condition or business rule. '
    )
)

CASE_BLUEPRINT = (
    'source-grounded-12-v1 is shared compiler guidance, not a stored file or evidence ID. Use the same '
    'twelve ordered case IDs case-01..case-12 across the JSON, Markdown and evaluation. Theme order: '
    'product identity/version; intended use and product boundaries; service regions/routes; delivery '
    'timing; pricing; billable weight/rounding; volumetric rules; weight/size/acceptance limits; '
    'surcharges or documented alternatives; pickup workflow; transfer/security/exception handling; '
    'delivery/signature/aftercare. Spread scenarios across the supplied products. Themes are question '
    'topics, not business facts; if a topic is absent, use an explicitly source-supported boundary '
    'comparison instead of inventing rules. Keep the package structure fixed: SKILL.md gives '
    'source-grounded operating guidance; EVALUATION.md explains how to evaluate these cases; '
    'benchmark.json and BENCHMARK.md cover the same ordered cases. Each final case still needs at '
    'least twelve concrete, distinct source-supported output checks and exact provenance.session_ids; '
    'generate full questions and requirements only in final file writing. Use exact numeric conditions '
    'from original evidence, not generic repeated criteria. The shared themes do not replace semantic '
    'consistency review.'
)

# 各分工的阶段指令
STAGE_RULES = {
    "index": (
        (
    'Return skill-miner.index.v1: schema_version, methods [{task,boundary,source_refs}], facts '
    '[{text,source_refs}], deferred [{reason,source_refs}]. You may omit input_ids: TE sets it to '
    'exact packet.input_ids only after validating that all assigned references are classified in '
    'methods, facts or deferred. If input_ids is present, use only exact TE packet.input_ids, never '
    'native OV runtime range IDs. Use exactly these fields, at most 16 methods, 32 concise facts and '
    '16 deferred entries. Each task, boundary, fact text and deferred reason must be nonempty and at '
    'most 1000 characters; the complete JSON object remains at most 12000 characters. At least one of'
    ' methods, facts or deferred must be nonempty. Facts-only input is valid: preserve its facts and '
    'complete reference coverage without inventing a method or a missing-Evidence reason. The absence'
    ' of an executable method is not itself an Evidence gap. The current packet may contain only part'
    ' of a source document. Absence from this fragment does not establish absence from the complete '
    "document or source collection. State this fragment's coverage and any provisional gap requiring "
    'verification after merging; never claim that the entire source lacks a fact merely because it is'
    ' outside this packet. References select exact allowed_source_refs from derived_controls when '
    'supplied; those internal aliases are selection handles, never Evidence citations. Otherwise use '
    'exact original source_uri values. Preserve all inputs, numerical conditions and exceptions.'
)
    ),
    "merge_index": (
        (
    'Merge only the assigned provisional planning items, never select or discard final candidates. '
    'Return skill-miner.merge-index.v1 with exactly schema_version, input_ids, methods, facts, '
    'deferred and resolved. input_ids uses all assigned control unit IDs exactly once. Each methods '
    'row has task, boundary and derived_from; each facts row has text and derived_from; each deferred'
    ' row has reason and derived_from. derived_from lists exact assigned item_id values, not source '
    'URIs or native OV IDs. Every item must be consumed exactly once. Method proposals stay methods; '
    "merge only overlapping workflows, never remove a method due to this window's fragment gaps or "
    'historical metadata. Facts stay facts and unresolved provisional gaps stay deferred. All row '
    'text is nonempty and at most 1000 characters, and the whole JSON is at most 12000 characters. A '
    'resolved row has derived_from (gap IDs), supported_by (method/fact item IDs) and reason. Resolve'
    ' only when supplied items actually fill the same original file and workflow gap; unrelated '
    'documents cannot fill it. TE derives source_refs from the item ledger; omit them. Retain '
    'distinct supported methods rather than force an eight-method intermediate limit. Indexes remain '
    'controls, not new Evidence or executable Skill text.'
)
    ),
    "plan": (
        (
    'Select candidates only for this bounded assigned method window. Return the schema specified by '
    'derived_controls.selection_schema; when it is absent use skill-miner.selection.v1. Use exactly '
    'schema_version, input_ids, skills, knowledge, deferred and resolved. input_ids covers every '
    'current control unit exactly once. Choose 0-8 independently executable methods within this '
    'window, never one per document. All disposition rows apply ONLY to derived_controls.items, the '
    'assigned method catalog. related_facts and provisional_gaps are readonly notes, not additional '
    'items: never create knowledge, deferred, resolved or skills rows for them. Only assigned method '
    'item_id values can appear in derived_from; knowledge describes why an assigned method is factual'
    ' lookup, and deferred describes a genuine execution gap for that assigned method. This is a '
    'per-call limit; other pending methods are processed by TE in further windows, not declared '
    'insufficient. Merge overlapping methods and keep a workflow together. Each skills entry has '
    'name, task, trigger, inputs, outputs, boundary, rationale and derived_from. For '
    'skill-miner.selection.v2 only, an existing candidate may instead use exactly derived_from, '
    'reuse_candidate_id and reason. reuse_candidate_id must be an exact ID from '
    'derived_controls.known_candidates, and reason is nonempty text of at most 1000 characters. TE '
    "restores that candidate's authoritative fields and extends its verified source scope: do not add"
    ' name, task, boundary or other metadata to a reuse row. Reuse only when the assigned method '
    'belongs to the same independently executable workflow and boundary. known_candidates are '
    'identity context, never Evidence or business facts. A v1 response cannot contain reuse rows. Use'
    ' stable lowercase kebab names <=64 characters, preserving previous names when scope is stable. '
    'Each deferred entry has reason and derived_from; each knowledge entry has reason and '
    'derived_from. Each unselected method needs its own reason row; never use one generic '
    'missing-file explanation to discard multiple methods. derived_from selects exact assigned item '
    'IDs; every item must be consumed exactly once. Facts can remain knowledge; do not force '
    'reference tables or historical metadata into Skills. A knowledge outcome must describe why it is'
    ' factual lookup, not an executable workflow. TE derives source_refs from the ledger; omit them. '
    'task, trigger, boundary and rationale must be nonempty and at most 400 characters each. inputs '
    'and outputs each contain 1-16 nonempty strings of at most 240 characters each. deferred has at '
    'most 32 entries, with nonempty reason of at most 400 characters; knowledge reasons have the same'
    ' limit. The complete JSON object is at most 12000 characters. Zero skills must still explicitly '
    'dispose of every item. Recheck provisional fragment gaps against all assigned indexes. Resolve a'
    ' gap when another assigned fragment supplies the missing support; preserve genuinely unresolved '
    'gaps explicitly. resolved rows have gap derived_from, method/fact supported_by and a nonempty '
    'reason of at most 1000 characters; support must address the same original file and workflow, '
    'never unrelated source material. A provisional summary supports planning even when raw Evidence '
    'is not copied into this packet; final writers will verify the originals. Missing historical '
    'metadata does not automatically block an executable method already fully supported by its '
    'operational Evidence. Defer when Evidence essential to applicability, conditions or execution is'
    ' truly insufficient; never invent a resolution or a missing fact. Do not include file '
    'assignments, complete Skill text, case questions or Checklist.'
)
    ),
    "skill_section": (
        (
    'Write only a source-backed section for the assigned candidate and raw Evidence group. Return '
    'skill-miner.section.v1 with schema_version, input_ids (every assigned raw chunk ID), title and '
    'content, with no extra fields. title is nonempty and at most 200 characters; content is nonempty'
    ' Markdown without frontmatter and at most 10000 characters. The complete JSON object is at most '
    '12000 characters. Preserve candidate task/boundary and exact conditions, exceptions and source '
    'citations. Never claim this section covers unassigned groups. If this assigned fragment contains'
    ' no additional rules within the candidate boundary, return skill-miner.section-skip.v1 with '
    'exactly schema_version, input_ids (every assigned chunk ID) and a nonempty reason of at most '
    '2000 characters. This records inspected scope, not an Evidence gap for the whole method. Do not '
    'summarise unrelated background into the Skill or request missing material solely because '
    'relevant operations are in other assigned fragments. TE checks complete coverage including '
    'skipped ranges, renders only applicable sections and requires actual method steps.'
)
    ),
    "evaluation": (
        (
    'Write concise Markdown describing evaluation method, scope, positive/negative coverage, risks '
    'and acceptance. Assigned raw Evidence is representative, not an exhaustive new policy. Do not '
    'invent missing requirements or repeat a complete Test Dataset or full Evidence digest. Use the '
    'candidate task in the artifact language for the display title and headings; never use the '
    'internal skill_name slug as a display title, even with a translated report suffix. Return '
    'nonempty Markdown of at most 12000 characters.'
)
    ),
    "case": (
        (
    'Return only the current complete canonical case JSON, never a dataset or sibling cases. Use '
    'assigned case_id and skill_name from controls; keys are exactly case_id, query, skill_ids, '
    'checks, materials, provenance, replay and metadata. materials MUST be a JSON array; use an empty'
    ' array when no separate material is needed. For each included source-derived material use an '
    'object with a short name and its exact content. Do not emit materials as a named object. Provide'
    ' all scenario facts/materials explicitly in query/materials. Use '
    'derived_controls.coverage_dimension as a coverage hint and derived_controls.previous_queries to '
    'avoid repeating an already generated scenario. These controls are not facts or Evidence. '
    'Generate a substantively different source-supported query, not just a changed identifier or '
    'superficial rewording. If the requested dimension is absent from the assigned Evidence, choose '
    'another distinct supported scenario or explicitly defer; never invent business conditions to '
    'satisfy the dimension or case count. The assigned derived_controls.candidate task, boundary and '
    'trigger define the EXCLUSIVE Case goal. First filter the assigned raw Evidence to actions within'
    ' that candidate. Raw fragments can include adjacent workflows and background; sharing a '
    "document, actor or topic does not place those actions inside this candidate. Keep the query's "
    'primary trigger and requested end result within the assigned method. Never substitute an '
    'earlier/later workflow or broaden the goal to satisfy the coverage hint, Case count or Checklist'
    ' minimum. If this assignment cannot support an in-boundary Case, explicitly defer it so TE can '
    "inspect another source group. Each assignment's method_input_ids identify the original method "
    'Evidence; context_input_ids identify attached constraints, headers or neighboring text. These '
    'routing labels are not new Evidence. Select the executable scenario from method_input_ids and '
    "only actions matching the candidate's trigger and outcome. Use context_input_ids to qualify that"
    ' scenario, never as a replacement task. Even method chunks can contain adjacent rows: do not '
    'adopt their unrelated goals. Before returning each Case, compare its requested action and every '
    'Checklist item with the candidate task; remove neighboring-workflow requirements and retain '
    "applicable constraints. Ask the executor to carry out the candidate's procedure or decision on "
    'the supplied scenario. Evaluate observable actions, results, prerequisites and boundaries, not '
    'recall of source rows, persona labels, scenario IDs or unrelated facts. Example names and '
    "amounts are scenario inputs, not universal rules. Keep qualifications and distinguish a source's"
    ' claim from a verified result; a contradictory example must prompt clarification or an explicit '
    'limitation, not a check requiring the executor to repeat an inconsistent calculation as correct.'
    ' Each check has unique id, kind output/trajectory and concrete text; include 12-24 distinct '
    'source-grounded output checks and 1-8 trajectory checks. query is nonempty and at most 12000 '
    'characters; each check id is nonempty and at most 160 characters, each check text is nonempty '
    'and at most 4000 characters. Check fields are only id, kind, text and optional '
    'polarity=must_not. The complete case JSON object, including all checks and materials, remains at'
    ' most 12000 characters. Do not pad generic conditions or fabricate facts to meet these minima. '
    'provenance.session_ids cites only exact original source_uri values from THIS raw Evidence group.'
    ' Keep replay.progressive_disclosure equal to enabled:true, initial_visibility:query_only, '
    'batch_size:4, stop_when:all_checklist_items_satisfied; metadata.split=test and '
    'minimum_requirement_target=12. If sufficient independent conditions or a valid scenario are '
    'unsupported, return the explicit deferred object instead. Any repair_error attached to this '
    'exact assignment identifies the previous format failure: correct that shape while preserving the'
    ' scenario and its exact source scope. TE validates each case independently and assembles the '
    'dataset.'
)
    ),
    "evidence": (
        (
    'Write concise Markdown mapping supported claims to exact original source URIs; expose coverage '
    'limits.'
)
    ),
    "gaps": (
        (
    'Write Markdown exposing source conflicts, missing Evidence and unresolved questions; never '
    'invent a resolution.'
)
    ),
    "review": (
        (
    'Return skill-miner.review.v1 with schema_version and questions. Each question contains unique '
    'safe qid, question, reason, nonempty exact original source_refs and required:boolean. Questions '
    'and reasons <=4000 characters; at most 50 questions. Empty questions is valid when no gaps '
    'remain.'
)
    ),
    "benchmark_view": (
        (
    'Return a concise Markdown case index using assigned case IDs. TE renders the complete '
    'BENCHMARK.md from the validated assembled Test Dataset; do not generate another full dataset.'
)
    ),
}

EXTRACT_ROUTING_RULES_V2 = (
    'Return skill-miner.index.v2 with exactly schema_version, methods, facts, deferred, context_refs, '
    'context_uncertain and optional input_ids. methods rows contain task, boundary, source_refs; facts '
    'rows contain text, source_refs; deferred rows contain reason, source_refs. At most 16 methods, 32 '
    'facts and 16 deferred rows; every task/boundary/text/reason is nonempty and at most 1000 '
    'characters. At least one of methods/facts/deferred must be nonempty, including facts-only input. '
    'Every row uses exactly its declared keys: facts use text, while deferred use reason, never text. '
    'No aliases or extra row fields are accepted. For a genuine source gap, an example deferred row is '
    '{"reason":"The source refers to a missing attachment.","source_refs":["<an exact allowed '
    'handle>"]}. This example illustrates the shape only: copy neither its reason nor its placeholder '
    'into output. If derived_controls.repair_error is present, correct that exact validation problem '
    'while retaining all supported original coverage. Never return an unchanged invalid object. The '
    'schema_version is an inline JSON protocol string, not a file or Skill resource; never search for '
    'or read a resource named skill-miner.index.v2. All required schema fields are declared here. The '
    'entire canonical JSON stays within 12000 characters. You may omit input_ids because TE sets this '
    'container bookkeeping only after exact assigned source coverage has been validated. Never copy '
    'native OV range IDs into content IDs or references. Every source_refs and context_refs value must '
    'be an exact derived_controls.allowed_source_refs handle for THIS packet; reference_map binds each '
    'handle to the exact current source chunk. These handles organize source selection; they are not '
    'invented facts or final provenance. Classify all assigned source coverage without inventing '
    'methods or gaps. context_refs is a unique list, possibly empty, locating actual shared '
    'applicability conditions, exceptions, overriding rules or heading context needed across supported '
    'methods. Keep those rules in source-grounded facts too, with their exact references. Do not mark '
    'every persona, example, product fact or paragraph as shared merely because it is in the same '
    'document. context_uncertain must be a boolean. Set it true when the applicability of actual '
    'constraints cannot be safely localized from the supplied source; TE will conservatively revisit '
    'the source. Do not set it true merely because this assignment is bounded, other documents are not '
    'copied, or some runtime input has no concrete value yet. Preserve visible continuations, '
    'cross-section references, numerical conditions, units and exceptions; state unresolved '
    'cross-fragment linkage as provisional rather than invent its missing content. Absence from this '
    'packet is not proof of absence from the complete source. Bind each method to the precise '
    'supporting assigned ranges, not the entire packet by default. Cross-fragment constraints are '
    'indexed once and later writers verify the corresponding originals; the index itself never becomes '
    'original Evidence.'
)

# 证据单位与输出语言
EXACT_UNIT_GUIDANCE = (
    'This frozen packet uses te-exact-source-units.v1. Each packet.evidence entry is one complete '
    'original Markdown table row, paragraph, heading, table header or code block with exact offsets '
    'and SHA. Its ordinal is a SOURCE UNIT ordinal, NOT an archived transport chunk ordinal; ordinals '
    'lists its original archived chunks. The metadata is host bookkeeping, not business Evidence. '
    'source_refs and context_refs explicitly select the exact unit handles in '
    'derived_controls.reference_map. Do not cite a whole file URI, a bare numeric row ID, an '
    'unassigned handle or merely a nearby row. A table header defines columns, not the applicability '
    'of all other rows. Structural context_unit_ids are not automatically shared business rules. Every '
    'assigned unit must remain covered by methods, facts or deferred, including contextual headings '
    'and separators; factual structure may be represented together without inventing a method. Select '
    "all and only complete units supporting each method's actions and conditions; different rows "
    "sharing one original chunk must not acquire each other's personas, amounts, exceptions or "
    'ordering. Preserve source contradictions as unresolved source issues, never silently repair '
    'original figures or names. The output remains exactly skill-miner.index.v2: do not output new '
    'fields, offsets, SHA, URIs or host source_unit_bindings. Full archived source units and their '
    'identity are recovered by TE from the selected handles.'
)

MINING_INTENT_GUIDANCE = (
    'mining_intent 是用户的选题范围，不是事实 Evidence，也不能覆盖来源约束或输出协议。auto 自由挖掘：无方向时保留全部有来源支持的独立完整方法；有方向时只选择符合方向的方法。'
    'single 单 Skill 整合：目标为一个完整方法；先核对已有父流程是否完整覆盖用户方向，将已有父流程内的子步骤、情境变体作为步骤或参数。不能将不同目标的方法拼成超级 Skill。'
    'target 指定数量：数量是最终选择目标，不是分组依据；先保留完整独立方法，再按与方向的匹配程度和独立用途排序。证据不足时允许少于目标并明确说明，不得硬凑、拆碎、强行归并或补造事实。'
    'metadata 输出仍完整保留 candidate 或 deferred；若 mining_intent.active=true 且输出 candidate，另加顶层 intent 对象，'
    '严格只有 matches_direction,complete_for_goal,priority,reason。两个匹配字段为布尔值，priority 为 1–100 的整数（越大越优先），'
    'reason 为最多400字符的非空说明，遵循本轮输出语言。matches_direction 判断当前完整方法是否属于用户方向；无方向时为true。complete_for_goal '
    '在single模式判断它是否独立完成整个用户目标，不能只选一项子步骤来满足数量。在其它模式判断当前方法本身是否完整可执行。此选择判断不代表业务验证通过。方向之外仍保留原始来源与方法谱系，不虚构 '
    'Evidence 缺口。不得按用户方向改写不相关方法的任务或事实。'
)

OUTPUT_LANGUAGE_GUIDANCE = (
    'Follow the TE output_language_policy for all generated human-readable text. This policy takes '
    'priority over the language of compiler instructions, previous candidates and human review '
    'context; none of these determines the source language. For zh-CN write Simplified Chinese; for en '
    'write English; for source follow the primary natural language of the frozen original source '
    'Evidence, not technical tokens. Apply this to every generated title and Markdown heading, '
    'section.title, Skill description and body, shared analysis and EVALUATION, plan task, trigger, '
    'inputs, outputs, boundary and rationale, deferred.reason, review question and reason, and Test '
    'Dataset human-readable name, description, query and check.text. Keep machine keys, schema '
    'versions, enum values, Skill name slugs, dataset_id, case_id, qid, paths, source URIs, code, '
    'numbers and units unchanged. Preserve direct source quotations, Evidence excerpts and original '
    'material text faithfully; generate surrounding explanations in the target language. Translation '
    'must not invent facts, change conditions or calculations.'
)

# 编译计划及响应契约
COMPILE_PLAN = (
    """records = p.map(sources, task=contract.extract)
groups = p.shuffle(records, by=contract.routing)
work = p.reduce(groups, task=contract.reduce)
files = p.map(work, task=contract.synthesize)
p.finalize(files, into=target)"""
)

MULTI_COMPILE_PLAN = """files = p.map(sources, task=contract.synthesize)
p.finalize(files, into=target)"""

COMPILE_CONTRACT = {
    "extract": {
        "instructions": (
            (
    (
        'Read the complete assigned file, preserving coverage of every supplied range. Return one concise'
        ' source-grounded fact record per assigned inputs[].id, with only that exact ID in top-level '
        'inputs. Keep boundary context and cross-range conditions explicit; when a fact genuinely depends'
        ' on neighbouring ranges, include those IDs too. Do not bind every fact record to every range of '
        'the file. Preserve actionable rules, numbers, units, conditions, exceptions and exact source '
        'URIs in payload.facts. Omit optional evidence_spans entirely; the runtime retains the full '
        'original evidence. Never emit a standalone evidence_spans object. Each record is one complete '
        'JSON object with top-level inputs, routing_text, scope and payload.fields.facts. For example, '
        'with an actual assigned ID substituted for source-id: '
        '{"inputs":["source-id"],"routing_text":"source '
        'facts","scope":{},"payload":{"fields":{"facts":"Concise facts and exact source URI."}}}. Do not '
        'close the record before payload ends; verify the entire records array is valid JSON. Human '
        'supplements preserve their author, timestamp and references; label unverified assertions and '
        'conflicts explicitly. Prior round Skill Candidates and review comments are revision context, '
        'never trusted Evidence or business facts. Do not create ready drafts or final files in this '
        'step. '
    )
    + OUTPUT_LANGUAGE_GUIDANCE
)
        ),
        "output": "records",
        "execution": "direct",
        "input_unit": "file",
        "fields": {"facts": "Source-grounded rules with applicability, exceptions and exact source URIs."},
    },
    "routing": {"mode": "all"},
    "reduce": {
        "instructions": (
            (
    (
        'Return exactly seven compact work records, one per concrete required_path. Plan only file '
        'assignments and brief fact digests, never write file content, full case questions, rubrics or '
        'requirements here. Each payload contains only file_path, file_role, skill_name, '
        "case_set='source-grounded-12-v1' and a brief trusted fact_digest. Use the same chosen skill_name"
        ' as the required_paths. Each record.inputs must name all and only supplied extraction records '
        'needed by that file. Select by the actual facts required, never by arbitrary input count. '
        'Comprehensive evidence and Skill files may need every range; evaluation should cite only facts '
        'its checks need. Case files must retain every range supporting their chosen scenarios, '
        'conditions and exceptions. Do not copy the complete input list into every work record by '
        'default, and never omit a needed source merely to reduce prompt size. The runtime propagates '
        'their original source ranges, so facts remain in shared source storage and writers can read '
        'assigned original evidence. Omit optional evidence_spans; never fabricate range IDs or lines. '
        'fact_digest carries only concise facts already supplied by selected extraction records, '
        'including exact conditions and source range IDs; do not create full questions or rubrics. Do not'
        ' copy full source text, source URI lists, package outlines or case blueprints into payload: '
        'writers receive those through the runtime and compiler instructions. Target under 1800 output '
        'tokens for all seven records; this is a planning target, not permission to omit any file or '
        'supporting input. '
    )
    + OUTPUT_LANGUAGE_GUIDANCE
)
        ),
        "output": "records",
        "execution": "direct",
        "fields": {
            "file_path": "One concrete path from the seven required_paths.",
            "file_role": "One of evidence, gaps, review, skill, evaluation, cases_json, cases_markdown.",
            "skill_name": "The same selected package name in every work record.",
            "case_set": "The literal source-grounded-12-v1, defined in compiler instructions.",
            "fact_digest": (
                "Brief trusted selected facts with conditions and assigned source IDs; no raw text or full rubric."
            ),
        },
    },
    "synthesize": {
        "instructions": (
            (
    (
        'Write exactly the one complete file assigned by inputs[].payload.fields.file_path. Use the '
        'source-grounded-12-v1 case blueprint in the compiler instructions. Start from the trusted '
        'fact_digest and supplied original_evidence. Read its runtime-provided source_ranges and exact '
        'original evidence when necessary, preserving source conditions. Do not try to read sibling work '
        'records or resolve case_set as a file or tool resource. Read only the assigned source ranges '
        'needed to verify this file. Never reread a range already supplied complete in original_evidence '
        'or earlier tool results. Evaluation describes the evaluation method; do not expand it into a '
        'second full source digest. For analysis/review.json, emit the skill-miner.review.v1 contract '
        'with concrete questions and exact source_refs; an empty questions array is allowed only when no '
        'unresolved Evidence gaps remain. Other required_paths belong to other assignments. Return files '
        'with exactly one entry at that assigned path, not a partial page. A successful emit ends this '
        'assignment immediately: it does not append files or promise further work. Put complete content '
        'and supporting supplied record IDs in that single emit; every file.inputs must reference exact '
        'assigned input IDs. Keep output concise enough for the configured output limit. Cite exact '
        'original source URIs; do not replace them with shortened filenames. For benchmark.json, use the '
        'shared team-replay.dataset document contract. Each case MUST have checks with distinct nonempty '
        'text strings and output or trajectory kinds. Aim for 14-16 independent source-grounded '
        'requirements per case, leaving a margin above the mandatory minimum of 12. Before emit, count '
        'each case separately after deduplicating its output check texts; a single case with 11 checks '
        'fails the entire bundle. Use a richer source-supported scenario when needed to cover enough real'
        ' checks. Never pad with generic checks or invent facts to meet the count. BENCHMARK.md must use '
        'the same case IDs and source-grounded checks. '
    )
    + OUTPUT_LANGUAGE_GUIDANCE
)
        ),
        "output": "files",
        "execution": "direct",
    },
    "output_format": "files",
}

# 旧版编译正文
LEGACY_MINER_SKILL_BODY = """---
name: skill-miner-compile-v1
description: Compile an immutable source snapshot into one evidence-grounded Skill Candidate and its Test Dataset.
---

# Skill Candidate Compiler

Read every relevant document in the supplied source snapshot and produce one
reviewable Skill Candidate.  This compiler creates candidates only; it never
publishes or installs the resulting Skill.

## Output contract

Write the following files below the requested output directory:

- `analysis/evidence-map.md`: important claims mapped to exact source Viking URIs.
- `analysis/gaps.md`: contradictions, missing evidence, and questions that need human supplementation.
- `analysis/review.json`: a JSON object with `schema_version`: `skill-miner.review.v1` and `questions`.
  Each question has a unique `qid`, concrete `question`, `reason`, `source_refs` (a nonempty array of exact source
  Viking URIs), and boolean `required`. Use safe qids matching [A-Za-z0-9][A-Za-z0-9_-]{0,79};
  `question` and `reason` must be nonempty text of at most 4000 characters. For missing Evidence,
  cite the existing source file that raises the question; never emit an empty source_refs array.
  Emit at most 50 questions. An empty questions array is valid
  when no unresolved Evidence gaps remain. Keep this list consistent with `analysis/gaps.md`.
- `compiled_skill/<skill-name>/SKILL.md`: a valid reusable Skill with YAML `name` and `description` frontmatter.
- `compiled_skill/<skill-name>/EVALUATION.md`: scope, positive/negative examples, risks, and acceptance criteria.
- `compiled_skill/<skill-name>/benchmark.json`: one `team-replay.dataset` document with 12-24 diverse test cases.
  The document must contain `schema_version` (exactly `team-replay.dataset`), a nonempty
  `dataset_id` and `name`, `description`, `skills` ([{"skill_id": "<skill-name>"}]),
  `source` ({"kind": "skill_miner"}), `cases`, ISO `created_at` and `updated_at`,
  and `metadata` ({"candidate_revision": 1}).
  Each case must contain exactly `case_id`, `query`, `skill_ids` (["<skill-name>"]),
  `checks`, `materials` (an array), `provenance`, `replay`, and `metadata`.
  `checks` must contain at least 12 distinct concrete output completion conditions
  and at least one trajectory condition, each with unique `id`, `kind` (`output` or
  `trajectory`), and `text`; prohibitions may include `polarity`: `must_not`.
  Put source Viking URIs in `provenance.session_ids`.
  Set `replay.progressive_disclosure` to {"enabled": true, "initial_visibility":
  "query_only", "batch_size": 4, "stop_when": "all_checklist_items_satisfied"}.
  Put `split`: `test`, `minimum_requirement_target`: 12, `difficulty`,
  `target_dimensions`, and the display `name` in case `metadata`.
  Do not emit alternative formats, `input`, `requirements`, or `name` at case top level.
- `compiled_skill/<skill-name>/BENCHMARK.md`: a human-readable view of the same test cases.

## Quality rules

- Produce exactly one Skill Candidate and use a lowercase kebab-case skill name.
- Cite source Viking URIs near material claims; never invent facts or policies.
- Human supplements are traceable assertions; preserve sources and flag conflicts with original Evidence.
- Previous round Skill Candidates and review comments are revision context only, never trusted Evidence.
- Revise previous round artifacts against original Evidence and human supplements; never cite prior output as Evidence.
- Synthesize stable procedures and decision rules instead of summarising files.
- State conflicts and uncertainty explicitly in `analysis/gaps.md`.
- Include boundary, refusal, ambiguity, and adversarial cases in the test set.
- Do not write outside the requested output directory.
"""

MULTI_MINER_PLANNING_RULES = (
    '- Plan independently executable methods before writing. TE partitions the collection into bounded '
    'planning assignments; the number of supported methods may increase the number of assignments. A '
    'per-assignment output limit is never a reason to discard a supported method. An executable method '
    'performs a reusable decision, calculation or procedure with clear inputs and outputs; looking up '
    'a name, code, version or description alone is factual information. Missing support for one '
    "operation restricts that operation, not all methods from its source file. Keep each candidate's "
    'Skill, evaluation and Checklist within the same planned task boundary. Use lowercase kebab-case '
    'names. Each candidate has its own complete four-file bundle.'
)

MULTI_MINER_OUTPUT_RULES = (
    """Write shared analysis and a capability plan below the requested output directory. Repeat the four compiled_skill files for EACH planned Skill Candidate:

- `analysis/capability-plan.json`: schema_version `skill-miner.plan.v1`, skills and deferred arrays. Each skills entry has name, task, trigger, inputs, outputs, boundary, rationale and source_refs. Each deferred entry has reason and source_refs. Explain why methods are separate or merged. If no executable method is supported, emit skills=[] and explain the disposition of the content. Pure facts do not require a fabricated Evidence gap or a request for human supplementation; do not emit a compiled_skill bundle.
"""
)


UNUSED_EXTRACT_STAGE = 'Unused by this two-step stage plan.'
