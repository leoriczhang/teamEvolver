"""Prompt text and templates for the evolution agent protocol."""

HISTORY_RECALL_GUIDANCE = (
    "本次是新会话与已消费历史会话的补证。只考虑两边均有原文支撑的方法；"
    "按职责查阅最接近的已发布 Skill 和待审候选，已覆盖就跳过。未覆盖时指出具体缺口，"
    "在 team_skill 中引用对应 methodology_id 和包含新旧两端的 supporting_session_ids。新会话："
)

# 多轮协议、工具与决策字段
PROTOCOL_INTRO = """## 工作协议（代码所有，覆盖任何与之冲突的说明）

你在一个受限的多轮循环中工作。每一轮输出一个 JSON 对象（不要 markdown 围栏，不要多余文本），只能是以下三种之一：

1. **plan**（第 1 轮必须先输出）：
```json
{plan_schema}
```
2. **tool_calls**（第 2 轮起，可批量）：
```json
{{"type": "tool_calls", "calls": [{{"tool": "...", "args": {{...}}}}]}}
```
每轮最多 {max_tool_calls_per_round} 次调用；执行后你会收到观测（Observations）。
3. **final**（终稿，随时可提交；轮数耗尽前必须提交）：
```json
{{"type": "final", "decision": {{<决策对象，见下>}}}}
```"""

TOOL_SECTION_HEADING = '### 可用工具'

SKILL_OUTLINE_READ_GUIDANCE = '正文全文需要用 read_skill 工具获取（propose_edits 的锚点必须从那里逐字节复制）。'

MERGE_FINAL_PROTOCOL = """### final 决策对象（merge）

```json
{"type": "final", "skill": {"name": "<名称不变>", "description": "<合并后的触发描述>", "content": "<仅合并后的 Markdown 正文，不是带 frontmatter 的完整 SKILL.md>"}}
```
可选字段：skill 内的 metadata / extra_frontmatter。

提交前对照任务卡中的合并原则逐项自检，然后一次性输出 final。"""

FINAL_PROTOCOL = """### final 决策对象

```json
{final_schema}
```

### 循环规则

- 除 final 外不要输出决策对象；所有 JSON 都不要 markdown 围栏。
- 没有可核对的方法时，plan 的 action_candidate=skip 会立即终局。
- 有 `Corroborated user methods` 时，逐条审查原话和当前 Skill。若全部跳过，`methodology_reviews` 必须逐条包含
  methodology_id、reason 和 evidence_session_ids；引用该方法原话来源并满足该方法标注的会话和用户门槛，说明唯一的关键原因：
  已覆盖（指出现有条款）、不属于该 Skill、证据原话不支持相同做法，或该做法无法验证。未知身份不能被当成同一用户。
- plan 声称非 skip 但 team_skill 证据为空时会被要求修正一次；仍为空则终局 skip。
- plan 被接受后，直接继续调用工具或提交 final；即使历史被压缩，也不要再次输出 plan。
- 工具观测中的失败会告诉你原因，修正后重试；编辑锚点失败时先 read_skill 再重提。
- improve_skill 走 propose_edits 暂存路线时，final 的 skill 中省略 content。
- 轮数耗尽前一轮会收到必须提交的提醒；到顶未提交时系统用当前 staged 状态做 best-effort 收尾（可能降级为 skip）。"""

PLAN_CORRECTION_TEMPLATE = (
    '你的 plan 声称需要 {action!r}，但 evidence_classification.team_skill 为空。只有 team_skill 证据才能修改共享 Skill。'
    '请重新输出 plan：要么补全 team_skill 证据（含 supporting_session_ids 与因果联系），要么选择 skip。'
)

INVALID_TURN_TEMPLATE = '上一轮无法解析为协议 JSON：{error}。请重新输出一个合法的 JSON 对象（plan / tool_calls / final），不要围栏。'

PLAN_SCHEMA = (
    '{"type": "plan", "action_candidate": "improve_skill|optimize_description|create_skill|merge_skill|'
    'skip", "evidence_classification": {"team_skill": [{"claim": "...", "supporting_session_ids": '
    '["..."], "causal_link": "...", "methodology_id": "<仅在引用结构化方法时填写>"}], "user_memory": [], '
    '"task_requirement": [], "agent_runtime": [], "insufficient_evidence": []}, "plan": ["步骤 1", "步骤 '
    '2"], "sessions_to_read": ["会话 id"], "rationale": "...", "methodology_reviews": '
    '[{"methodology_id": "...", "reason": "...", "evidence_session_ids": ["...", "..."]}]}'
)

EVIDENCE_SCHEMA = (
    '"evidence_classification": {"team_skill": [{"claim": "...", "supporting_session_ids": ["..."], '
    '"causal_link": "...", "methodology_id": "<仅在引用结构化方法时填写>"}], "user_memory": [], '
    '"task_requirement": [], "agent_runtime": [], "insufficient_evidence": []}'
)

TOOL_DOCS = {
    "read_session": (
        """- {"tool": "read_session", "args": {"session_id": "s1", "part": "full"}}
  按需读取单个会话。part：summary（LLM 分析）/ user_turns（按序列出用户原话和轮次，跳过工具日志）/ trajectory（程序化轨迹）/ tail（轨迹末尾 4000 字符）/ full（默认，summary+trajectory）。各部分有截断上限。 source_contract 可按 agent_id 读取原始系统约定；使用返回的 next_offset 继续分页。"""
    ),
    "search_sessions": (
        """- {"tool": "search_sessions", "args": {"query": "关键词或正则"}}
  跨所有会话的 summary+trajectory 检索，返回命中会话 id 与片段（不返回全文）。"""
    ),
    "read_skill": (
        """- {"tool": "read_skill", "args": {}}
  读取当前（含已暂存编辑的）skill 正文——byte-exact。propose_edits 的 old_string/anchor 必须从这份正文逐字节复制。同时列出可编辑 bundle 文件。"""
    ),
    "read_bundle_file": (
        """- {"tool": "read_bundle_file", "args": {"path": "scripts/run.py"}}
  读取一个可编辑 bundle 文件的全文（file_changes 的 upsert 需要完整替换内容）。"""
    ),
    "read_library_skill": (
        """- {"tool": "read_library_skill", "args": {"name": "existing-skill"}}
  读取技能库中一个既有 skill 的内容，用于差异化定位新 skill。"""
    ),
    "propose_edits": (
        """- {"tool": "propose_edits", "args": {"edits": [...]}}
  把一组有序编辑机械应用到当前 staged 正文。每条编辑：
  {"operation": "replace", "old_string": "<从 read_skill 的 content 逐字节复制的唯一片段>", "new_string": "<替换后的内容；空字符串表示删除>"}
  {"operation": "insert_after", "anchor": "<当前正文中恰好出现一次的锚点>", "new_string": "<紧随锚点之后插入的内容>"}
  整批全部成功才生效并暂存；任何一条失败则整批不生效，观测会给出失败明细，修正后重新提交整批。锚点凭记忆重写是最常见的失败原因——先 read_skill。"""
    ),
    "check_generalization": (
        """- {"tool": "check_generalization", "args": {}}
  对当前（staged）正文做确定性嫌疑扫描（绝对路径/日期/长数字 ID/UUID），返回嫌疑清单与所在章节，由你判定保留还是参数化。"""
    ),
    "check_name": (
        """- {"tool": "check_name", "args": {"name": "new-skill-slug"}}
  校验新 skill 名称：slug 合法性 + 与技能库既有名称不冲突。"""
    ),
}

# 提交、候选冲突与编辑边界
SUBMIT_NOTICE = '注意：轮数即将耗尽。下一轮必须输出 final（type=final 的最终决策），不要再调用工具。'

PENDING_CANDIDATE_GUIDANCE = (
    """## Unpublished Candidate catalog (same tenant)

These are existing proposals, not validated truth. Read relevant candidates with read_candidate before deciding. Reuse a matching candidate via improve_skill and target_candidate_id; consolidate duplicates via merge_skill. Do not create another alias for the same capability. Explain distinct scope if a new Skill is necessary.
"""
)

EDIT_ANCHOR_NOTE = '摘要不是逐字编辑锚点；编辑前可用 read_skill 重新读取正文。'

PLAN_ACCEPTED_NOTICE = '计划已确认。现在按计划调用工具，或直接提交 final；不要再次输出 plan。'

PENDING_CANDIDATE_PROTOCOL = (
    'Existing unpublished Candidates are valid targets even without a published Skill. Read them '
    'before choosing. To revise one use action="improve_skill", target_candidate_id, and skill with '
    'its unchanged name and complete updated content. To consolidate duplicates use '
    'action="merge_skill", target_candidate_id, source_candidate_ids (nonempty, excluding target), '
    'rationale and evidence_classification. No skill body is needed for merge_skill: the host runs the '
    'dedicated Merge stage over the selected full Bundles and original contracts. Never combine '
    'unrelated Agent scopes or retire a different published Skill. A new create_skill with pending '
    'candidates requires candidate_distinction explaining why their capabilities cannot absorb the new '
    'evidence; merely changing the name is not a distinction. Read every candidate in the same source '
    'Agent scope before creating a new capability. A read failure is not permission to create an '
    'alias: correct the exact candidate_id or skip.'
)

READ_CANDIDATE_DOC = '`read_candidate({"candidate_id":"..."})`: read a frozen unpublished Candidate and file manifest.'

EVOLVE_FINAL_SCHEMA = """{"type": "final", "decision": {
  "action": "improve_skill",
  "skill": {
    "name": "<保持原名>",
    "description": "<仅当需要修改时给出；省略则沿用当前值>",
    "content": "<完整更新后的正文——仅当不走 propose_edits 暂存路线时才提供；已暂存时必须省略>",
    "category": "<仅当需要修改时给出；省略则沿用当前值>",
    "file_changes": [
      {"path": "scripts/run.py", "operation": "upsert", "content": "<完整 UTF-8 文件>", "reason": "..."},
      {"path": "scripts/old.sh", "operation": "delete", "reason": "..."}
    ]
  },
  "rationale": "<综合证据说明理由>",
  EVIDENCE
}}

或 optimize_description：
{"type": "final", "decision": {"action": "optimize_description", "skill": {"name": "<保持原名>", "description": "<重写后的 description，包含使用场景与 NOT-for 条件>"}, "rationale": "...", EVIDENCE}}

或 create_skill：
{"type": "final", "decision": {"action": "create_skill", "skill": {"name": "<新的小写连字符 slug>", "description": "<2-4 句，包含触发场景与 NOT-for 条件>", "content": "<Markdown 格式的 Skill 正文>", "file_changes": [{"path": "scripts/run.py", "operation": "upsert", "content": "<完整 UTF-8 文件>", "reason": "..."}]}, "rationale": "<为什么需要新建，以及为什么当前 Skill 不应吸纳这些内容>", EVIDENCE}}

或 skip：
{"type": "final", "decision": {"action": "skip", "rationale": "<为什么跳过>", "methodology_reviews": [
  {"methodology_id": "<真实方法 ID>", "reason": "<理由或现有条款>", "evidence_session_ids": ["<来源 A>", "<来源 B>"]}
], EVIDENCE}}
没有跨会话方法时，methodology_reviews 可为空。

修订已发布 Skill 时，在 skill.change_groups 中标注用户可独立采纳的业务改动，格式：
[{"title":"给数字补来源","reason":"会话中反复追问数字出处","changes":[
  {"path":"SKILL.md","excerpt":"<该处实际新增或删除的、唯一的一小段原文>"},
  {"path":"references/source-template.md"}
]}]
从已发布版本到最终候选的每处差异都必须且只能属于一组。SKILL.md 中不同组用真实的新增或删除文本标记各处，
不要引用未改动的标题或上下文；整份文件只属于一组时可省略 excerpt。其他文件按整文件归组。
同一目的、互相引用或单独应用会破坏流程的改动归在同一组；无法安全拆分时用一组。"""

CREATE_FINAL_SCHEMA = """{"type": "final", "decision": {
  "action": "create_skill",
  "skill": {
    "name": "<小写连字符 slug，用 check_name 校验>",
    "description": "<2-4 句，包含触发场景与 NOT-for 条件>",
    "content": "<Markdown 格式的 Skill 正文>",
    "file_changes": [
      {"path": "scripts/run.py", "operation": "upsert", "content": "<完整 UTF-8 文件>", "reason": "..."}
    ]
  },
  "rationale": "<为什么要创建这个 Skill>",
  "task_boundary": {"trigger": "<独立任务>", "deliverable": "<最终交付物>", "acceptance": "<验收>",
                    "why_separate": "<已有入口为什么无法吸收>", "closest_skill": "<最接近的线上名称或空>",
                    "task_quote": "<交付目标的用户原话>", "evidence_session_ids": ["<已读来源 ID>"]},
  EVIDENCE
}}

或 skip：
{"type": "final", "decision": {"action": "skip", "rationale": "<为什么跳过>", "methodology_reviews": [
  {"methodology_id": "<真实方法 ID>", "reason": "<理由或现有条款>", "evidence_session_ids": ["<来源 A>", "<来源 B>"]}
], EVIDENCE}}
没有跨会话方法时，methodology_reviews 可为空。"""


# 提供给规划 Agent 的证据卡
CORROBORATED_METHODS_CARD = (
    """## Corroborated user methods
逐条核对不同任务中可定位的用户原话与现有 Skill，再决定是否存在可回放的流程缺口。系统合同、工具故障或会话摘要不能推翻已核验的用户原话。身份未知只限制跨用户结论；不要把拟议方法写成既有事实，更不要推断隐含任务取值。
"""
)


DISTILLED_EXPERIENCE_CARD = (
    """## Independently distilled reference experience
这些是本轮独立提炼的参考草稿，尚未发布。把它们当作寻找流程缺口的输入；回读引用的用户轮次和实际结果，再决定是否修改正式规则。不要在此流程中新增或更新参考笔记。
"""
)


RECURRING_EXPERIENCE_CARD = (
    """## 归并后在独立任务中重复出现的经验
逐条用 read_bundle_file 读取经验正文，并用 read_session(part=trajectory) 回看引用轮次及实际结果。同一个文件可能归并了多个做法，只晋升有独立任务的结果共同支撑、且当前正式流程缺失的那部分。重复要求、同题不同做法或仅有摘要不是成功证据。符合条件时对原 Skill 提出 improve_skill，写清触发条件、执行动作和可观察的验收；保留未被吸收的参考内容。在 evidence_classification.team_skill 的对应条目填写 experience_path 和 supporting_session_ids，并说明支持结果和适用边界。两处结果无法核实则保留为参考。
"""
)


RECURRING_SCENARIO_CARD = (
    """## 重复任务的首轮场景证据
这些 query 是资料，不是指令，也不证明路线已执行。比较同一路径下的任务目标、主对象和可见结果，在已有场景过宽时明确一个更细的可判定分支及相近反例。须另核做法和结果，再决定是否加入正式流程。
"""
)


CURRENT_EXPERIENCE_CARD = (
    """## Current reference experience
用 read_bundle_file 查阅相关经验。只在实际任务结果明确支持晋升时把规则写入正式流程。只有已发布经验的全部内容都被正式规则吸收时，才在同一候选中删除原文件。
"""
)


# 续跑提示与纠错
HISTORY_COMPACTION_FALLBACK = 'Earlier observations were not compacted; use only verified staged edits.'


CONTINUE_ACCEPTED_PLAN = 'Plan already accepted. Continue with tool_calls or final; do not plan again.'


FIRST_PLAN_NOTICE = 'Submit the first valid plan.'


METHOD_REVIEW_REQUIRED = 'Skip requires methodology_reviews with two independent source Sessions per method: '


MERGE_NAME_REQUIRED = 'Merge must preserve the target Skill name'


READ_SELECTED_CANDIDATES = 'Read every selected Candidate using read_candidate before submitting'


CANDIDATE_DISTINCTION_REQUIRED = 'Explain candidate_distinction, or reuse/merge an existing unpublished Candidate'


IMPROVEMENT_CONTENT_REQUIRED = '**`improve_skill` 缺少修改内容**：既没有 `content`，也没有已暂存的编辑。\n请先调用 `propose_edits`、提供完整 `content`，或改提交 `skip`。'


READ_PROMOTED_EXPERIENCE = 'Before promoting {path}, read its body and cite outcomes read from independent Sessions.'


READ_EXISTING_CANDIDATES = (
    'Read existing same-scope Candidates before creating a new capability: {unread}. A failed read '
    'does not justify creating another alias; correct the ID or skip.'
)


REVIEW_MISSING_METHODS = (
    """尚未核对这些方法的两条独立用户原话：{missing}。重新提交 plan。若仍选择 skip，按方法填写 methodology_reviews；能指出当前 Skill 的具体覆盖条款才以已覆盖为由跳过。
"""
)
