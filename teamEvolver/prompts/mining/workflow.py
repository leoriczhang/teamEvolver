"""Built-in prompt text and templates."""


# 工作流规划、索引与候选身份
DIRECT_WORKFLOW_RULES = (
    'Perform direct workflow planning for packet.stage=plan under te-direct-workflow-planning.v1. '
    'derived_controls.items contains at most 24 assigned original catalog methods, not intermediate '
    'merge proposals or additional original Evidence. Read every assigned item in this one packet. Use '
    'their traceable task, boundary and source lineage to organize complete reusable workflows; final '
    'writers verify business claims against the retained originals. Never invent procedures, facts, '
    'resources, calculations or a resolution for conflicting source statements. The same purpose and '
    'terminal output can have different people, examples, channels, durations, amounts, optional '
    'branches or supporting substeps. Treat those as parameters or source-supported conditional '
    'branches within the complete workflow, not separate Skills by default. Combine an assigned full '
    'workflow with its assigned constituent substeps in one disposition. Do not create both a complete '
    'workflow and a second Skill for its introduction, confirmation, objection handling or other '
    'constituent step just because that step adds detail. An optional extra action does not by itself '
    'change the independent purpose of its parent workflow. Preserve genuinely different purposes, '
    'terminal outputs and normative applicability boundaries; shared names, source files or individual '
    'operations alone never establish equivalence. No fixed corpus-wide candidate count or arbitrary '
    'compression ratio applies. Personal experiences and example values are supplied inputs, not '
    'prerequisites every user possesses or universal business rules. Do not make canonical boundaries '
    'exclude an optional same-workflow branch merely because the current window does not contain it. '
    'Preserve supported conditions and uncertainty accurately. When a source contains opposing or '
    'time-dependent statements, retain their qualifications or the unresolved conflict; do not select '
    'one as an unconditional rule or silently repair it. Use known_candidates only as exact canonical '
    'identity context, never as factual Evidence. An assigned method belonging to a known complete '
    'workflow must reuse that canonical candidate, including new source-supported examples, '
    'parameters, optional branches and substep details that leave its purpose and boundary stable. Do '
    'not mint a new name or duplicate child Skill to avoid canonical reuse. If canonical business '
    'fields truly require correction, use only an explicitly authorized v3 refinement; neither reuse '
    'nor naming authorizes a metadata rewrite. For a normal result, use '
    'derived_controls.selection_schema, either skill-miner.selection.v2 or skill-miner.selection.v3; '
    'when absent use skill-miner.selection.v2. Return exactly schema_version, input_ids, skills, '
    'knowledge, deferred and resolved. input_ids equals the complete exact derived_controls.input_ids '
    'container list, each once, never native OV runtime range IDs. Only exact assigned items[].item_id '
    'values may appear in derived_from. Every assigned method is disposed of exactly once across all '
    'rows, without omission or duplication. related_facts, provisional_gaps and known_candidates are '
    'readonly context, never extra disposition items; resolved is an empty array. Choose 0-8 complete '
    'independent workflows, including reuse and refinement rows in this per-response maximum. A new '
    'skills row has exactly derived_from, name, task, trigger, inputs, outputs, boundary and '
    'rationale. name is a stable lowercase kebab slug of at most 64 characters. task, trigger, '
    'boundary and rationale are nonempty, at most 400 characters each; inputs and outputs each have '
    '1-16 nonempty strings of at most 240 characters. A reuse row has exactly derived_from, '
    'reuse_candidate_id and reason. Copy an exact assigned known candidate ID and use a nonempty '
    'reason of at most 1000 characters; omit all authoritative metadata, source_refs and extra fields '
    'from that row. Each knowledge or deferred row has exactly derived_from and reason, consumes one '
    'assigned method and has a nonempty reason of at most 400 characters. Factual lookup can become '
    'knowledge; defer only genuinely unsupported execution, never a missing runtime input value, '
    'missing historical metadata or a limitation of this planning window. Zero skills still requires '
    'complete individual method dispositions. TE derives provenance from the exact item ledger; omit '
    'source_refs from normal dispositions. Do not emit Skill text, case questions, Checklist or file '
    'assignments. Keep the entire JSON within 12000 characters. The schema labels are inline protocol '
    'strings, not resources or files. There is one alternative when this assignment cannot produce a '
    "complete bounded normal result: return exactly schema_version='skill-miner.selection.capacity.v1',"
    ' input_ids, source_refs and reason. input_ids equals all exact derived_controls.input_ids, each '
    'once. source_refs equals the complete exact derived_controls.allowed_source_refs, each once, '
    'without shortening or adding references. reason is nonempty, at most 1000 characters, and '
    'explains either more than eight genuinely independent workflows after valid grouping/reuse, or a '
    'complete normal response that cannot fit the 12000-character output limit. TE will split the '
    'frozen assignment and retain every method. Capacity is neither an Evidence gap nor a successful '
    'partial selection: include no skills, dispositions or invented missing-resource explanation in '
    'this alternative. Do not force unrelated workflows together, discard items, truncate a response '
    'or classify executable methods as knowledge merely to avoid capacity. More than eight method '
    'items, personas or source references alone does not demonstrate capacity. Schema mistakes, '
    'unauthorized metadata changes and genuine Evidence insufficiency are not capacity reasons. For '
    '<=8 assigned methods, prefer concise complete dispositions; output-size capacity still requires '
    'an explanation of the irreducible supported content. An irreducible single-method result must '
    'never be concealed by claiming that its source needs supplementation.'
)

EXTRACT_ROUTING_RULES_V3 = (
    'Return skill-miner.index.v2 with exactly schema_version, methods, facts, deferred, context_refs, '
    'context_uncertain and optional input_ids. The protocol name is an inline JSON string, not a file '
    'or Skill resource. methods rows have exactly task, boundary, source_refs; facts rows have exactly '
    'text, source_refs; deferred rows have exactly reason, source_refs. At most 16 methods, 32 facts '
    'and 16 deferred rows. Each task, boundary, text and reason is nonempty and at most 1000 '
    'characters; the entire canonical JSON is at most 12000 characters. No extra row fields or aliases '
    'are accepted. At least one classification array is nonempty, including facts-only input. Classify '
    'all original coverage without inventing methods, facts or gaps. Every row source_refs and every '
    'context_refs entry uses an exact derived_controls.allowed_source_refs handle for THIS packet. '
    'reference_map binds handles to exact original chunks. Select precise supporting ranges, not all '
    'packet ranges by default. Retain complete assigned coverage across rows, including all supported '
    'method branches. input_ids may be omitted: TE sets this bookkeeping only after exact assigned '
    'source coverage is validated. Never copy native OV runtime range IDs into content references. '
    "Identify each executable workflow's independent purpose and terminal result in THIS window. When "
    'a complete workflow and its constituent steps are visible together, emit one method describing '
    'that complete workflow, including its supported operations and boundary. Do not also emit its '
    'opening, explanation, collection, confirmation or other included substeps as separate methods '
    'merely because they have their own intermediate outputs or headings. Different personas, '
    'examples, channels, amounts, timing or optional steps belong to one parameterized method when the '
    'independent purpose and terminal result are the same. Retain ALL assigned branch ranges in method '
    'source_refs. Describe the complete supported procedure and conditions in task/boundary, with '
    'example detail in facts. Preserve different purposes, independently needed terminal outputs and '
    'mandatory applicability limits; shared words, source files, audiences or tools alone do not '
    'justify merging. Two complementary steps at the same level are not equivalent just because both '
    'contribute to a broad outcome. Do not invent a parent workflow or its missing steps across '
    'windows. A visible partial method can retain its supported scope and continuation uncertainty '
    'without claiming the whole source lacks a procedure. Capacity, schema mistakes and a required '
    'runtime input without a concrete value are not Evidence gaps. Do not turn a supported method into '
    'deferred or factual lookup merely to fit the row limit, and do not force different workflows '
    'together to fit it. context_refs is a unique list, possibly empty, of exact handles containing a '
    'shared mandatory condition, exception or overriding rule needed across methods in THIS accepted '
    'unit. A rule must apply to more than one supported method here; proximity or a common heading '
    'does not establish shared applicability. For a facts-only unit, mark actual mandatory or '
    'overriding rules in context_refs even without a method here; TE retains unowned rules for every '
    'candidate. Keep each rule as a fact with exact references. A constraint needed by only one method '
    "belongs in that method's precise source_refs instead. Ordinary personas, examples, scenario "
    'lists, descriptions, intermediate steps and source headings are not shared constraints. Never '
    'mark every range, the whole document or an example table as shared merely because they are '
    'related. The host routes method-owned context locally; context_refs does not declare a '
    'corpus-wide rule. context_uncertain is a boolean: true only when an actual visible mandatory '
    'constraint has unresolved scope or linkage that cannot safely be localized from this window. Do '
    'not set it true simply because packets are bounded, another document is not copied, a method '
    'continues later or a runtime value is unknown. With no unresolved constraint use false; with no '
    'actual shared constraint use context_refs=[]. Preserve numerical comparisons, units, time '
    'qualifications, exceptions and conflicting statements; never silently choose one interpretation '
    "or fix an example's arithmetic. Personal experience and example values are conditional supplied "
    'inputs, not universal facts or prerequisites. Absence from this window is not absence from the '
    'complete source. A genuine deferred row uses reason, not text; for example {"reason":"A named '
    'attachment is unavailable in the assigned Evidence.","source_refs":["<an exact allowed '
    'handle>"]}. This illustrates shape only; never copy the placeholder or assume an attachment is '
    'missing. If derived_controls.repair_error is present, correct that exact validation issue without '
    'losing supported original coverage. The index selects source ranges; it never becomes factual '
    'Evidence for final business claims.'
)

WORKFLOW_IDENTITY_RULES = (
    'Compare only packet.derived_controls.identities under the existing identity grouping contract. '
    'Candidate metadata is planning context, never factual Evidence. Return exactly '
    '{"schema_version":"skill-miner.identity-groups.v2","candidate_ids":[all assigned '
    'IDs],"groups":[{"candidate_ids":[known IDs],"survivor_candidate_id":"one grouped known '
    'ID","reason":"nonempty reason"}]}. No other top-level or group fields are accepted. candidate_ids '
    'is exactly every assigned required_candidate_ids value once. groups form a complete disjoint '
    'partition, including singletons. Each reason is nonempty and at most 1000 characters. Keep the '
    'entire JSON within 12000 characters. Do not output new IDs, names, fields, facts or operations. '
    'For EVERY assigned identity, compare it against every other assigned identity before forming '
    'groups; do not stop after finding one plausible match or assume separately planned rows are '
    'independent. Check same-journey pairs, subset containment, duplicate terminal results, and a '
    'handoff or closing action already included in another complete phase. A singleton is allowed only '
    'after this overlap audit finds a concrete distinction in invocation trigger, independently needed '
    'terminal result, independently reusable procedure, or mandatory applicability boundary. Its '
    'reason must name the closest overlapping candidate and state that distinction; generic reasons '
    "such as '独立工作流' or 'different workflow' are insufficient. Merge a contained step into the most "
    'complete existing workflow when its canonical fields already cover the step; preserve the parent '
    'as survivor and retain all lineage. Never use a narrow step as survivor of a broader phase. '
    'Compare independent terminal purposes and outputs, rather than the number of listed steps or '
    'literal differences in task/input/output text. An intermediate confirmation, introduction, '
    'collected detail or other nested result is not a different independently needed terminal output '
    "merely because its metadata is shorter than the parent workflow's. Different granularity, "
    'training scenarios, audiences, example values, timing and optional branches alone do not '
    'establish an independent Skill. A complete workflow and its included step can represent one '
    'workflow when the step adds no independent terminal purpose or distinct mandatory boundary. A '
    'genuinely standalone step needs a supported independent invocation and a result needed on its '
    'own, with a materially different purpose or applicability. Preserve those independently usable '
    'workflows. Shared source, topic, tool, audience, generic trust or success language is '
    'insufficient for equivalence. Two complementary same-level steps are not equivalent just because '
    'both contribute to the same higher-level outcome: neither represents the complete other '
    'procedure. Distinct collection, analysis, decision, execution and delivery workflows remain '
    'separate when their terminal purposes and required results truly differ. survivor_candidate_id '
    "must be an exact existing candidate ID inside that group, including a singleton's own ID. Merging "
    'preserves its canonical task, trigger, inputs, outputs and boundary unchanged. Each identity has '
    'readonly authority_priority=[0 for previous authority else 1, original ordinal]. If a group '
    'contains previous authorities, nominate the lexicographically smallest authority_priority: the '
    'host retains that prior authority. Otherwise choose the existing complete workflow that already '
    'covers all members, even when it was created later. Never select a narrow constituent merely '
    "because it appears first. Only merge when the actual survivor's declared workflow covers all "
    'grouped operations, terminal purposes and mandatory boundaries. Extra source coverage cannot '
    'widen a narrow canonical task. Do not hide a second complete procedure inside the surviving '
    'narrow task or assume writers will silently rewrite its metadata. If containment is clear but a '
    'required prior survivor is too narrow, retain singletons and state that lossless reuse requires '
    'an explicitly authorized canonical correction; do not pretend they have different independent '
    'purposes just because their metadata differs. When genuine equivalence remains uncertain after '
    'the pairwise audit, retain singletons and name the exact missing distinction evidence in the '
    'reason; uncertainty cannot substitute for comparing the pair. The host preserves exact previous '
    'Case IDs, aliases and all original method/source lineage; this comparison cannot authorize a '
    'metadata rewrite or invent missing business Evidence.'
)

# 选择恢复和输入边界
DIRECT_SELECTION_RECOVERY_RULES = (
    'Only plan workflows from THIS assigned packet; do not write Skill text, cases or another stage. '
    'Disposition work is exactly derived_controls.items[].item_id. Before emitting, compare all '
    'assigned item IDs with the combined derived_from lists: each occurs EXACTLY ONCE, with no '
    'omission, duplicate or foreign ID. input_ids is separate container bookkeeping; its completeness '
    'does not prove complete method dispositions. One multi-stage item still has one lossless '
    'disposition, not the same ID in two rows. Never omit methods to repair another row or fit eight '
    'candidates; use the declared capacity alternative when genuinely needed. A known complete '
    "workflow's scenarios, parameters and nested steps use exactly {derived_from, reuse_candidate_id, "
    'reason}, with the exact existing ID and NO copied name, task, trigger, inputs, outputs, boundary '
    "or rationale. A current fragment's subset or clearer wording does not authorize a narrower "
    'same-name task or duplicate child. Keep genuinely different independent purposes separate. Only '
    'explicitly authorized v3 refinement may correct canonical business fields. For NEW descriptions, '
    'amounts, quantities, ages, durations, periods and allocations are supplied parameters or '
    'explicitly qualified examples, never fixed results for every user. Preserve product/contract '
    'applicability and as-of dates for historical amounts, rankings or status; a dated snapshot is not '
    'an unconditional current fact. Personal experience is optional and truthful. Unknown runtime '
    "facts stay unknown or require input: do not copy another persona's values, invent attachments, "
    'resolve source conflicts or guarantee case-dependent decisions. Formatting repair retains full '
    'assigned coverage and these business boundaries.'
)

LOCAL_SELECTION_CONTRACT_GUIDANCE_TEMPLATE = (
    """Normal selection has exactly SIX top-level keys: schema_version, input_ids, skills, knowledge, deferred, resolved. Reuse is a row INSIDE skills with ONLY reuse_candidate_id, reason, derived_from; copy an exact ID from derived_controls.known_candidates. There is no top-level reuse array or kind/name reuse form. A new skills row has the eight fields illustrated below. Shape-only v2 example; replace all placeholders from assigned controls, never copy its values, invent facts or fill missing dispositions to imitate it:
{example}
Use the actual derived_controls.selection_schema; this v2 example does not disable explicitly authorized v3 refinement or the existing capacity alternative. Every assigned method still has exactly one disposition; readonly notes and known candidates are not additional assigned items. All existing field limits, source coverage and canonical authority rules remain in force."""
)

INPUT_CLARITY_EXTRACT_GUIDANCE_TEMPLATE = (
    """The assigned packet JSON is ALREADY in supplied inputs[].payload.text; runtime line prefixes are a view, not packet content. Interpret ranges of that same URI in start_char order as one packet. Read supplied text, not a second file. Never call read_skill_resource for relative packet or output names, schema/protocol labels, or guessed README/template files; none declares a Skill attachment. Explicit separate attachments remain governed by existing policy. Emit ONE FileResponse.files row: path=the actual packet.output_path, inputs=supporting native IDs from THIS file Map, content=the complete index serialized as a JSON string. Inside content, source_refs/context_refs use exact derived_controls.allowed_source_refs handles; input_ids, if included, uses exact TE packet.input_ids, never native IDs. Complete shape-only index example:
{example}
Replace every placeholder. Choose all rows, context_refs and uncertainty from actual Evidence; empty arrays and false are not default decisions. Do not infer a method, fact or missing material from this example. A method must be taught by the source through actual actions, ordering or decision rules. A table of people, products, fields, identifiers or configuration values alone is factual reference data: do not invent a workflow to create, maintain or validate those records. Preserve it in facts with its original scope. Configuration or data-management procedures qualify only when the source actually supplies their steps or decision rules. Keep source contradictions explicit; do not promote inconsistent example arithmetic into verified rules. Keep all existing exact coverage, routing, business and 12000-character rules."""
)

# 紧凑计划与细化
COMPACT_PLAN_RULES = (
    "Do only this packet's assigned method dispositions, then emit ONE complete FileResponse file at "
    'packet.output_path and finish. Packet text is already in supplied inputs[].payload.text; there '
    'are no guessed packet/schema resources. Inner references use exact packet-local m/c/u handles '
    'where supplied, never native range IDs. FileResponse.inputs uses only the supplied native '
    'file-job IDs. Make one bounded selection; do not enumerate alternative partitions or repeatedly '
    'discuss IDs. Normal JSON uses exactly schema_version, input_ids, skills, knowledge, deferred, '
    'resolved. schema_version copies derived_controls.selection_schema; input_ids copies its exact '
    'declared container list. Every derived_from is a nonempty array of unique exact assigned m alias '
    'strings, e.g. ["m001","m002"], never objects such as [{"item_id":"m001"}] or a single string. '
    'Every items[].item_id occurs EXACTLY ONCE across all derived_from lists. Readonly '
    'related_facts/provisional_gaps/known_candidates are not extra disposition items or factual '
    'Evidence; resolved is []. Preserve all assigned methods and their original source lineage. Use '
    'the smallest complete set of independently reusable workflows. Before destinations, compare '
    'assigned methods for overlap/containment. Scenarios, personas, examples and included steps are '
    'parameters/branches, not destinations. Different purposes, terminal results or mandatory '
    'boundaries stay separate; shared source/topic/tool alone does not prove equivalence. Every new '
    'destination must have (1) its own source-supported invocation trigger, (2) a terminal result a '
    'user needs independently, and (3) a procedure reusable without completing its neighboring phase. '
    'Extra detail or an intermediate output is not enough. A complete phase and any assigned method '
    "that is only one of its steps must be combined in that phase's single row, with the constituent "
    "methods' source lineage preserved. Do not emit both the whole workflow and its introduction, "
    'collection, confirmation, referral, closing or other included step as another Candidate. Before '
    'finalizing, audit every proposed pair for same-journey overlap, subset containment, duplicate '
    'terminal results and phase actions; merge when a complete survivor covers both without changing '
    'its applicability boundary. Keep separate only when the triggers, standalone results, reusable '
    'procedures or mandatory boundaries materially differ. A narrower trigger inside a phase and an '
    'output filling one of its fields are branches, unless the source establishes independent use '
    'outside that phase and a needed result not already covered by it. Use no target Candidate count; '
    'do not create one Candidate per document, heading or extraction row. Never force unrelated '
    'methods together to meet a quota, invent a parent, narrow a method to justify a split, or '
    'silently expand its scope. Known same-workflow destinations use skills rows with ONLY '
    'reuse_candidate_id, reason, derived_from. The ID copies an exact supplied known candidate. '
    "Combine this destination's methods into one reuse row; do not copy or narrow canonical fields. "
    'New skills rows have exactly name, task, trigger, inputs, outputs, boundary, rationale, '
    'derived_from. name is a machine identifier: unique lowercase ASCII kebab slug <=64 chars, e.g. '
    'customer-appointment, never a Chinese display title. Follow the output language policy for '
    'human-readable task and descriptions; for zh-CN these and later Skill titles must remain Chinese. '
    'This selection has no title field. task/trigger/boundary/rationale are nonempty <=400 chars; '
    'inputs/outputs each contain 1-16 nonempty strings <=240 chars. Reuse reasons are nonempty <=1000 '
    'chars. knowledge/deferred rows have ONLY derived_from, reason, consume one assigned method each, '
    'reason <=400 chars. Lookup may become knowledge. Static records or configuration fields without a '
    'source-taught procedure also become knowledge; never invent maintenance, validation or other '
    'actions to make them executable. Defer only essential unsupported business Evidence, never '
    'missing runtime inputs or historical metadata. Do not invent steps, unknown facts, attachments or '
    'source-conflict resolutions. Example amounts/periods/persona values stay supplied parameters or '
    'qualified examples; historical claims retain applicability/as-of dates; personal experience is '
    'optional and truthful. At most EIGHT distinct Candidate destinations can be returned in this '
    'response, including known reuse/refinement. This is a capacity boundary, not an objective to '
    'compress every window into eight. If lossless independent destinations exceed eight, or a '
    'complete result cannot fit 12000 chars, emit the capacity alternative immediately; do not keep '
    'searching for forced mergers, omit methods, return a partial normal result or declare an Evidence '
    'gap. More than eight method rows alone is not capacity. Capacity has ONLY '
    "schema_version='skill-miner.selection.capacity.v1', input_ids, source_refs, reason. Copy the "
    'complete exact declared input_ids and allowed_source_refs, each once; reason is a short nonempty '
    'diagnostic <=200 chars, with no workflow-by-workflow discussion. TE will split the frozen window '
    'without losing methods. Normal/Capacity JSON stays <=12000 chars. Return no prose, Skill body, '
    'cases or Checklist. The host keeps all identity, source and later twelve-Case validation gates; '
    'this selection does not publish anything.'
)

COMPACT_REFINEMENT_RULES = (
    ' For authorized selection.v3 only, refinement rows have exactly revise_candidate_id, '
    'base_metadata_sha256, task, trigger, inputs, outputs, boundary, rationale, reason, derived_from. '
    'Copy the exact known ID/hash, require refinement_allowed=true and all derived_from belong to '
    'refinement_item_ids. All six business fields follow normal limits; reason is nonempty <=1000 '
    'chars. Correct only this same complete workflow from current source-backed proposals. Do not '
    'include name or Case IDs; the host preserves identity/custom Case IDs and audits the exact '
    'revision. No implicit metadata rewrite, guessed authorization, alternate-name bypass or v2 '
    'refinement.'
)

# 分区和业务元数据
PARTITION_RULES_TEMPLATE = (
    '当前协议 {protocol}。本阶段只归组方法索引，不生成候选metadata、Skill正文或案例。读取 inputs[].payload.text 中已给出的packet，不寻找猜测的资源。'
    'derived_controls.method_columns按顺序声明id、task、boundary、scope_id；method_rows每行严格按这些列读取，'
    'task/boundary均为完整索引文本。source_relationships.scope_columns声明id,files,refs列；'
    'scope_rows按列保存每个scope_id的完整来源短ID集合。索引与来源关系不是Evidence；同源、邻近、相似措辞或同主题不证明方法等价。宿主保留完整原记录、来源URI、范围、'
    "SHA与成员谱系。正常输出严格只有 schema_version, assignment_sha256, rows, reasons；schema_version='{schema}'，"
    'assignment_sha256原样复制derived_controls.assignment_sha256，禁止计算或猜测。'
    'rows每行严格为[method_id,destination]两个字符串，按derived_controls.disposition_columns读取。'
    '第一列必须按derived_controls.assigned_ids原顺序完整复制，每个方法恰好出现一次，不能遗漏、重复或重排。第二列只能是本包已提供的完整父方法ID、'
    '字符串knowledge或字符串deferred；不创建父ID。独立方法映射自己；选为父方法也必须显式映射自己，不能靠被子方法引用省略其行；禁止父指向别的父的链或环。'
    '知识/暂缓仍各保留该方法自己的行。例如assigned_ids=[m0001,m0002,m0003,m0004]，前两项是已给m0003完整流程内的步骤而第四项仅组织背景时，'
    'rows=[[m0001,m0003],[m0002,m0003],[m0003,m0003],[m0004,knowledge]]；所有字符串须JSON双引号。reasons严格为对象：'
    '只有多成员父方法ID和knowledge/deferred行的method_id作为键，各一个非空原因；单独映射自己的独立方法没有reason键，'
    '不加knowledge/deferred总类原因或未知键。上述例reasons只有m0003和m0004。TE从逐方法明确映射恢复成员数组及全部来源，不能指望TE替你补父行或遗漏行。'
    '正常结果不含input_ids、groups、independent、knowledge或deferred顶层数组。'
    '所有原因最多derived_controls.limits.reason_max_chars（200字符），遵循packet.output_language_policy；zh-CN用简体中文。'
    '禁止输出模型改写的来源、原文、source_refs或候选业务字段。比较整个已分配集合，包括后出现的方法，再选完整父方法；不用目标数量，不按文档、标题、行或提取条目拆Skill。'
    '重复变体与包含的子步骤只有在现有完整父方法的目的、终态产出、过程及强制适用边界已经覆盖它们时才能归入父方法。人物、渠道、示例、数量及内部步骤作为参数或分支；阶段内部的更窄触发条件、'
    '填充父流程某字段的中间产出不代表独立目标。保留子方法为独立项，必须有来源支持的父流程之外调用方式、独立需要的结果及可独立复用的过程。不同完整阶段若有独立需要的终态结果、调用条件或强制边界，'
    '仍须分开；不能因共享旅程、参与者或最终大目标吞并成超级流程。互补的同层步骤不等价，也不因串联便构成另一个Skill：旅程、课纲或人群模板若只排列已独立支持的阶段，且没有独立的跨阶段协调决策、'
    '交接约束及必要终态结果，归knowledge组织上下文；不以人物或人群参数另建跨阶段候选。来源确实支持上述协调方法时可独立保留。不能因出现得早选狭窄父方法，不能扩大父方法边界，'
    '也不能指望正文生成时修补错误包含关系。组reason说明真实父方法覆盖关系，不能只写同主题。包含关系不确定时保留已获支持的独立方法；只有该方法完整可执行范围无法支持才暂缓。静态描述、名称、'
    '配置字段、查找事实归knowledge，不得发明维护、校验、决策过程把事实变成方法。运行时未知值仍是输入。本包索引未包含原文不证明整个来源缺Evidence；不得发明附件缺失、业务事实或冲突解法。'
    '所有成员来源通过精确ID保留。此阶段没有固定24方法或8候选上限。完整输出须同时满足derived_controls.limits.max_output_chars及12000字符。'
    "若完整无损处置无法容纳，只输出容量替代形式：schema_version='{capacity_schema}',assignment_sha256,input_ids,reason。"
    '复制本包assignment_sha256；input_ids原样包含全部derived_controls.assigned_ids且各一次；reason非空且最多200字符。'
    '不含任何部分rows/reasons或其它处置。容量不足不是Evidence缺口，不得为容纳输出强行归并或遗漏方法。唯一输出packet.output_path，完成即结束。'
)

METADATA_RULES_TEMPLATE = (
    '当前协议 {protocol}。只为本packet已经归组的一个完整工作流生成一次canonical候选metadata。'
    'derived_controls.parent_id必须是member_ids中的现有方法；method_columns声明id,task,boundary,scope_id列，'
    'method_rows保留全部成员完整task/boundary；scope_id通过source_relationships.scopes映射files/refs短ID。'
    '阅读所有成员后再描述父流程，不能重新归组、遗漏已支持分支、引用兄弟组，或暗中扩大父流程目的及强制边界。这些索引和来源关系是控制上下文，不是Evidence。'
    '读取已提供的inputs[].payload.text，不搜索猜测的附件或schema资源。正常输出严格只有schema_version,assignment_sha256,candidate；'
    "schema_version='{schema}'，assignment_sha256原样复制derived_controls.assignment_sha256。"
    'candidate严格只有name,task,trigger,inputs,outputs,boundary,rationale七个字段。禁止derived_from、source_refs、'
    'member_ids、parent_id、title、Case ID、正文或Test Dataset；宿主恢复全部成员的完整谱系。name为最多64字符的小写ASCII kebab '
    'slug机器标识，不是展示标题。task/trigger/boundary/rationale各非空且最多400字符；inputs/outputs各为1至16项非空字符串数组，每项最多240字符。'
    '所有人类可读内容遵循packet.output_language_policy；zh-CN须简体中文，包括task及后续生成的展示标题和小节标题，不能以英文task代替中文标题。机器键、slug、'
    'schema、原文直接引述、数值和单位保持原样。候选须描述来源支持的完整可复用过程、独立调用触发条件、独立需要的终态结果和强制边界；内部动作及情境变体保持步骤或参数，不再拆候选。'
    '不得吞并有不同独立结果的另一完整阶段成为超级流程，不得用成员更多细节为扩大狭窄父方法找理由。若旅程、课纲或人群模板仅串联独立阶段，没有独立的跨阶段协调决策、交接约束及必要终态结果，'
    '应明确deferred，不得以人物或人群参数额外生成跨阶段Skill；它是组织上下文而非独立方法。真正有来源支持的协调方法仍可保留。不得把静态事实改写成操作方法。保留适用条件、例外、单位、'
    '顺序要求和未解决的原文冲突。金额、期限、人物和示例值保留为所提供的参数或有明确限定的例子，不能变通用事实；历史陈述保留时点及适用性，个人经验须真实且可选。不发明业务事实、前提、附件、规则、'
    '冲突解法或边界之外的决策。未知运行值放inputs，不当作来源缺口。索引只能组织工作；后续Skill正文和案例仍需核对原始Evidence，metadata结构通过不代表业务正确。'
    '若索引不能支持独立完整方法，或现有parent无法不靠发明来覆盖组，只能返回明确替代形式：schema_version,assignment_sha256,deferred；'
    'schema和SHA不变，deferred严格只有reason，非空且最多400字符，遵循输出语言。candidate和deferred互斥，不得为避免暂缓而发明父方法。'
    '区分方法支持不足与未知运行值；规划包无原文不证明来源缺Evidence。格式错误或输出容量问题不是业务暂缓理由。'
    '完整输出最多derived_controls.limits.max_output_chars且不得超过12000字符；唯一输出packet.output_path，完成即结束。'
)

WORKFLOW_METADATA_RULE = (
    'Describe only this complete assigned workflow. Method indexes and source relationships are '
    "planning context, not Evidence. The host restores every member's exact source bindings and "
    'original method identity. Do not repartition, invent a parent, widen a narrow method or turn '
    'static facts into procedures.'
)

DISPOSITION_CONTEXT_RULE = (
    'Only assigned items are dispositions. These notes are readonly routing context, not Evidence; '
    'never consume their IDs. Omitted notes do not establish an Evidence gap. Verify business rules '
    'against the frozen original ranges in subsequent writers and Cases.'
)

PLANNING_CONTROLS_RULE = (
    'Only items are disposition inputs. Related facts/gaps are readonly; never reference their IDs in '
    'derived_from/resolved. For this method-only window resolved must be [].'
)

BASELINE_PLANNING_CONTROLS_RULE = (
    'Only items are disposition inputs. related_facts/provisional_gaps are readonly; never reference '
    'their IDs in derived_from/resolved. For this method-only window resolved must be [].'
)

# 批处理和覆盖约束
WORKFLOW_BATCH_TRANSPORT_RULE = (
    'Map each input file independently as the workflow stage declared by its packet. Read its complete '
    'assigned controls, emit exactly packet.output_path and finalize those files. Never combine '
    'sibling packets, invent resource paths or generate another stage. '
)

SELECTION_COVERAGE_RULE = (
    "planning_coverage describes the previous response's exact item dispositions, not its input_ids "
    'header. Return every assigned items[].item_id exactly once across derived_from. Supply an '
    'explicit supported disposition for each missing_item_id; choose one supported destination for '
    'each duplicate_item_id; remove unknown_item_ids. Keep the complete exact input_ids header. Do not '
    'invent methods, automatically defer omitted items, alter canonical metadata or discard an item to '
    'make this diagnostic disappear.'
)

RESERVED_NAME_RULE = (
    'Every reserved_candidate_name belongs to an existing canonical workflow. Do not reuse any '
    'reserved name for different task/trigger/inputs/outputs/boundary, including earlier-attempt '
    'conflicts. If it is the same complete workflow and its full identity is in known_candidates, '
    'explicitly use {derived_from:[assigned method IDs],reuse_candidate_id:exact '
    'candidate_id,reason:reason}. Otherwise give the distinct workflow its own name. Never silently '
    'merge business fields, invent new method IDs, or drop an assigned method. Metadata is not '
    'original Evidence.'
)
