"""Built-in prompt text and templates."""


# 既有正文的追加、插入与修补
ADDITIVE_BODY_PATCH_RULE = """Generate an additive method patch, never rewrite a whole Skill or copy full dialogues.
The host renders all accepted steps and their attached conditions deterministically. Follow the exact
derived_controls.body_patch protocol, assignment_sha256, base_state_sha256, input_ids,
next_atom_id and Chinese title.
Use the candidate task/trigger/boundary as the exclusive operational goal. Only operative_ids can support
new steps. Context may explain a condition or an unresolved source claim; a neighboring scenario, shared
table heading, course journey or example cannot authorize a new operation outside this candidate.
Keep ONE reusable method. When a step already exists in atom_directory, attach only a genuinely new
condition/exception/example to that step; do not add duplicate persona/scenario versions of it. Preserve
optional nature, consent, timing additions, inputs, completion conditions and dependencies. Keep concrete
people, amounts, channels and company claims in their original scenario as replaceable parameters.
Compare explicit numerical totals and role references in the current raw Evidence: if they conflict,
record a Chinese conflict atom identifying the unresolved source issue, not an invented corrected fact.
Never turn training dialogue into authorization for real-world eligibility or purchase decisions.
Return exactly schema_version='skill-miner.body-patch.v1', assignment_sha256, base_state_sha256,
input_ids (ALL CURRENT source-unit IDs exactly once), title, add, attach, step_order, no_change_reason.
add rows have exactly id, kind (step/limit/example/conflict), text, support_ids. attach rows additionally
have parent_id, kind (condition/example/conflict), and must point to an existing or newly added step.
IDs continue from next_atom_id, counting all add rows first then attach rows. step_order is an exact
permutation of ALL existing plus new step IDs, in execution order, not source traversal order. Reordering
does not delete or replace atoms or their conditions. All text and titles must be Chinese. Each atom text
is at most 1200 characters. No new atom: use empty add/attach and explain in Chinese no_change_reason;
when atoms are added that reason is empty. A no-add reorder needs a Chinese explanation there.
Current source IDs are support, old atom_directory is generated context and never new Evidence. The
entire JSON must fit 12000 characters. If this CURRENT assignment needs smaller inputs, return exactly
schema_version='skill-miner.body-patch.capacity.v1', assignment_sha256, base_state_sha256, input_ids and
a Chinese reason (max400). Never omit input IDs, truncate raw sources or remove an old condition to fit.
"""

INCREMENTAL_BODY_RULE = """Maintain ONE complete reusable method for the assigned candidate. The previous_body control is an
unreviewed generated working copy from this SAME candidate and round, not new Evidence. Read the current raw
Evidence and integrate its relevant additions into that copy. Output the entire updated method, never append
another complete version for a persona, source or scenario. Keep one procedure with conditional branches and
parameterized examples. Preserve earlier supported steps, conditions, exceptions, source citations and unresolved
conflicts; do not silently discard them when compressing. Current raw Evidence may correct an earlier draft error;
explain conflicting source claims instead of choosing one as fact. Optional steps stay optional, added durations
stay additions, and consent prerequisites stay attached to the corresponding action. Example amounts, names and
company facts are parameters of their stated scenarios, not universal rules. Preserve the source task boundary;
illustrative or training material must not become authorization for real-world purchase or eligibility decisions.
Do not copy long dialogues, invent steps from reference tables, or extend the candidate into neighboring methods.
Prefer a concise method organized by trigger, inputs, ordered actions/branches, completion and limits; detail must
serve execution. Return skill-miner.section.v1 with exactly schema_version, input_ids (ONLY all CURRENT assigned
raw chunk IDs), a short method title and complete Markdown content without frontmatter, at most 10000 characters.
The complete JSON must fit 12000 characters. If the CURRENT batch adds no applicable rule or correction, return
skill-miner.section-skip.v1 with exactly schema_version, input_ids and reason; TE retains the previous working copy.
This skip records inspected current scope, never a whole-method Evidence gap. Every source batch remains archived;
the final Skill contains the latest integrated method, not the concatenation of working copies."""

BODY_INSERT_RULE = """For packets with derived_controls.body_insert, use the following contract instead of
rewriting a complete Skill. previous_body is the complete generated draft for THIS candidate and round,
not new Evidence. Read it completely and inspect all current raw Evidence. Return exactly schema_version
skill-miner.body-insert.v1, base_body_sha256, input_ids, title, insert and no_change_reason. Preserve the
exact frozen Chinese title, base hash and ALL current input IDs. insert is a list of objects with exactly
anchor_id, text, support_ids. Each anchor_id comes from body_insert.anchors; the host inserts text at the
END of that section, before the next heading. Each text is at most 1200 characters and support_ids is a
nonempty subset of current raw input IDs. Only add genuinely new operational conditions, exceptions,
concise steps or parameterized examples within the candidate's task/trigger/boundary. Attach conditions
to their corresponding section. Do not repeat steps, copy whole dialogues, or introduce neighboring
workflows or persona versions. Never return old paragraphs or another complete body. The host preserves
all existing text, timing, consent prerequisites, citations and unresolved issues byte for byte. If raw
Evidence conflicts with a draft claim, add an explicit Chinese unresolved correction/conflict note at
that claim's section; do not treat the draft as trusted Evidence or invent a resolution. Keep optional
steps optional, additional time additional, example names/amounts/company claims as source parameters,
and training separate from real purchase/eligibility decisions. All new text/reasons/headings are Chinese.
No new rule: insert=[] and give a Chinese no_change_reason; otherwise no_change_reason="". The entire
JSON must fit 12000 characters. If CURRENT additions need a smaller source batch, return exactly
schema_version=skill-miner.body-insert.capacity.v1, base_body_sha256, input_ids, reason (Chinese, <=400).
Do not omit inputs, truncate raw sources, overwrite old conditions or return a whole-section revision.
Packets without body_insert retain the integrated-body contract below.
"""

BODY_PATCH_RULE = (
    '当前 input_ids 必须逐项列出本批已查看的全部原文单元，不得漏项、重复或增加。support_ids 只选择当前原文单元。旧 atom 目录是定位上下文，不是新的 Evidence。'
    '已有相同步骤的新条件必须 attach 到其稳定 ID，勿因另一人物或来源重复 add 同一步骤。add step 必须至少有一个 operative 原文单元支持，context '
    '不能独立授权新增步骤。attach 只能指向已有或本批新增的 step；条件、例外必须随所属动作保留。只允许新增和标记未决 conflict，不允许覆盖、删除、合并旧 atom '
    '或自动裁定冲突事实。新 ID 从 next_atom_id 起，按 add 然后 attach 的顺序连续编号。step_order 必须是全部已有及新增 step ID 的严格全排列，'
    '表示执行顺序，不是来源遍历顺序。可以据本批 Evidence 调整顺序但不得删步骤或条件；无新增的顺序调整需在 no_change_reason 说明依据。title 首次生成后冻结；'
    '后续必须原样返回。全部面向人的标题、文字和理由必须中文。无新增时 add/attach 均为空，并填写中文 no_change_reason；有新增时该字段为空字符串。容量不足返回完整 '
    'capacity schema，禁止截断来源、旧状态、条件或半份 patch。'
)

# 产物证据及历史上下文
ARTIFACT_BATCH_INSTRUCTION = (
    "本 Compile 包含最多八份互相独立的 packet 文件。每个 file Map 只处理自己文件，"
    "只输出该 packet.output_path 对应的一个完整文件。不得合并、读取或引用兄弟 packet。"
    "FileResponse.inputs 仅当前 file Map 的原生输入 IDs；内容内 input_ids 使用该 packet 的逻辑 IDs。"
    "不同输出路径保持独立；Finalize 收集结果，TE 逐文件验收。"
)

ARTIFACT_PACKET_EVIDENCE_RULE = (
    "Only this packet's original Evidence supports this independent file. Absence in this bounded "
    'fragment is not a whole-method Evidence gap.'
)

ARTIFACT_REVISION_CONTEXT_RULE = (
    'Current raw Evidence supports additions/corrections. The complete previous working copy is '
    'generated context from this candidate and round, not new Evidence. Preserve its supported rules '
    'and citations while integrating the current batch; never concatenate duplicate workflows.'
)
