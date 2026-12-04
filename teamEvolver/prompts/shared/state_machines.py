"""Declarative state graphs for built-in Prompt execution paths."""

# 共用状态图
GRAPH_TEMPLATES = {
    "validated_call": {
        "initial": "prepare",
        "states": (
            ("prepare", "{input}", "input"),
            ("model", "调用模型", "model"),
            ("validate", "校验模型输出", "gate"),
            ("complete", "{output}", "terminal"),
            ("unavailable", "{failure}", "terminal"),
        ),
        "transitions": (
            ("prepare", "model", "input_ready", "输入就绪"),
            ("model", "validate", "response", "收到回复"),
            ("model", "unavailable", "call_failed", "调用失败或未能完成"),
            ("validate", "complete", "accepted", "结果通过校验"),
            ("validate", "unavailable", "invalid", "结果不符合要求，无法继续"),
        ),
        "optional_transitions": {
            "retry": (("validate", "model", "retry", "{retry}"),),
            "next_batch": (("validate", "prepare", "next_batch", "{next_batch}"),),
            "cached": (("prepare", "validate", "cache_hit", "命中缓存，复核已有输出"),),
        },
    },
    "skill_loop": {
        "initial": "turn",
        "states": (
            ("turn", "模型回合 · 首轮要求 plan", "model"),
            ("plan", "检查计划", "gate"),
            ("tools", "执行工具并返回观测", "action"),
            ("final", "校验最终决策", "gate"),
            ("budget", "轮数耗尽", "gate"),
            ("complete", "提交模型结果", "terminal"),
            ("skip", "跳过", "terminal"),
            ("unavailable", "无可提交结果", "terminal"),
        ),
        "transitions": (
            ("turn", "plan", "plan", "收到 plan"),
            ("turn", "tools", "tool_calls", "收到 tool_calls"),
            ("turn", "final", "final", "收到 final"),
            ("turn", "turn", "parse_error", "协议解析失败，返回修正说明"),
            ("turn", "budget", "round_limit", "达到轮数上限且未提交"),
            ("turn", "unavailable", "call_failed", "模型调用失败"),
            ("plan", "skip", "plan_skip", "模型选择跳过"),
            ("plan", "turn", "plan_accepted", "计划通过"),
            ("tools", "turn", "observations", "下一轮读取观测"),
            ("final", "complete", "accepted", "决策通过校验"),
            ("final", "turn", "final_rejected", "校验拒绝且还有轮数"),
            ("final", "budget", "final_rejected_at_limit", "最后一轮校验未通过"),
            ("budget", "unavailable", "no_result", "无可用结果"),
        ),
        "optional_transitions": {
            "team_evidence": (
                ("plan", "turn", "plan_correction", "缺少团队 Skill 证据，返回一次修正机会"),
                ("plan", "skip", "plan_gate_skip", "修正后仍缺少团队 Skill 证据"),
                ("budget", "complete", "staged_result", "有符合条件的暂存编辑，可尽力提交"),
            )
        },
    },
    "compile": {
        "initial": "prepare",
        "states": (
            ("prepare", "组装本次证据和编译指令", "input"),
            ("compile", "由 OpenViking 执行 Compile", "model"),
            ("review", "读取 Compile 结果", "gate"),
            ("complete", "{output}", "terminal"),
            ("unavailable", "编译未完成或产出未通过检查", "terminal"),
        ),
        "transitions": (
            ("prepare", "compile", "submitted", "提交 Compile"),
            ("compile", "review", "compile_finished", "Compile 完成"),
            ("compile", "unavailable", "compile_failed", "Compile 失败"),
            ("review", "complete", "accepted", "所需结果可用"),
            ("review", "unavailable", "rejected", "缺少可用结果"),
        ),
        "optional_transitions": {
            "assignments": (("review", "prepare", "next_assignment", "处理下一组分工或补做失效分工"),)
        },
    },
    "probe": {
        "initial": "model",
        "states": (
            ("model", "发送 Reply OK.", "model"),
            ("complete", "返回模型回复", "terminal"),
            ("unavailable", "记录模型调用失败", "terminal"),
        ),
        "transitions": (
            ("model", "complete", "response", "收到回复"),
            ("model", "unavailable", "call_failed", "调用失败"),
        ),
    },
}

# 工作台流程
STUDIO_MACHINES = {
    "analyze_session": (
        "validated_call",
        {"input": "组装会话轨迹和适用规则", "output": "分类、摘要、评分齐全", "failure": "会话分析失败"},
    ),
    "analyze_trace_badcase": (
        "validated_call",
        {
            "input": "组装当前 Trace 批次",
            "output": "全部 Trace 结果齐全",
            "failure": "Trace 分析失败",
            "retry": "身份或结果不完整，且本批还有重试机会",
            "next_batch": "本批通过，还有待分析的 Trace",
        },
    ),
    "evolve_skill": ("skill_loop", {"team_evidence": True}),
    "create_skill": ("skill_loop", {"team_evidence": True}),
    "merge": ("skill_loop", {}),
    "dataset_synthesis": (
        "validated_call",
        {
            "input": "组装 Session 证据和回放样本",
            "output": "生成有效的测试案例",
            "failure": "无可用模型案例，由调用方决定是否回退",
        },
    ),
    "replay_checklist": (
        "validated_call",
        {"input": "组装 Checklist、轨迹和产物", "output": "返回逐项裁判报告", "failure": "裁判不可用"},
    ),
}

# 内部流程
INTERNAL_MACHINES = {
    "session_split": (
        "会话主题切分",
        "会话接入",
        "validated_call",
        {"input": "组装有序对话轮次", "output": "返回主题分段", "failure": "保留原会话"},
    ),
    "evidence_summary": (
        "长证据摘要",
        "会话接入",
        "validated_call",
        {
            "input": "拆分需要压缩的证据",
            "output": "合并已校验摘要",
            "failure": "无法得到完整证据摘要",
            "retry": "覆盖校验未通过，提高输出预算后重试本批",
            "next_batch": "继续处理需压缩证据",
            "cached": True,
        },
    ),
    "candidate_assessment": (
        "Candidate 验证策略与审阅",
        "技能进化",
        "validated_call",
        {"input": "组装候选与验证证据", "output": "返回验证策略及审阅结论", "failure": "没有通过校验的审阅结果"},
    ),
    "model_probe": ("模型连通性探测", "技能进化", "probe", {}),
    "replay_input_contract": (
        "回放附件需求判定",
        "回放",
        "validated_call",
        {"input": "组装回放任务与来源材料线索", "output": "返回是否需要附件", "failure": "判定不可用"},
    ),
    "replay_evidence_extract": (
        "长回放轨迹摘录",
        "回放",
        "validated_call",
        {
            "input": "取当前长轨迹分块",
            "output": "生成已核对的原文摘录",
            "failure": "本次摘录不可用",
            "next_batch": "仍有分块待核对（分块可并行）",
        },
    ),
    "replay_user_feedback": (
        "回放用户反馈模拟",
        "回放",
        "validated_call",
        {"input": "组装最新回复和允许提出的要求", "output": "返回用户追问", "failure": "追问不符合协议或模型不可用"},
    ),
    "memory_aggregation": ("团队 Memory 聚合", "团队 Memory", "compile", {"output": "读取聚合结果"}),
    "memory_maintenance": ("团队 Memory 维护", "团队 Memory", "compile", {"output": "读取维护结果"}),
}

# 挖掘与编译流程
MACHINE_FAMILIES = (
    (
        "mining",
        "挖掘分工",
        "compile",
        {"output": "读取并校验当前分工的产出", "assignments": True},
        {
            "index": "来源抽取与索引",
            "merge_index": "归并来源索引",
            "plan": "选择和规划工作流",
            "refinement": "修订工作流业务元数据",
            "workflow_partition": "工作流归组",
            "workflow_metadata": "工作流元数据",
            "identity_group": "候选身份去重",
            "identity_partition": "候选身份分区归并",
            "skill_section": "生成或修订 Skill 正文",
            "evaluation": "生成验证蓝图",
            "case": "生成 Replay Case",
            "case_group": "批量生成 Replay Case",
            "evidence_review": "暂缓方法与证据复核",
            "evidence": "证据整理",
            "gaps": "证据缺口整理",
            "review": "挖掘结果审阅",
            "benchmark_view": "基准结果视图",
        },
    ),
    (
        "compiler",
        "编译 Skill",
        "compile",
        {"output": "读取编译产出"},
        {
            "ov_compile": "当前挖掘编译 Skill",
            "legacy": "旧版单候选编译 Skill",
            "native": "原生整轮编译 Skill",
            "task": "按任务编译 Skill",
            "knowledge_point_v1": "知识点编译 v1",
            "knowledge_point_v2": "知识点编译 v2",
            "knowledge_point_v3": "知识点编译 v3",
            "knowledge_point_v4": "知识点编译 v4",
            "knowledge_point_v5": "知识点编译 v5",
            "knowledge_point_v6": "知识点编译 v6",
            "knowledge_point_v7": "知识点编译 v7",
            "knowledge_point_v8": "知识点编译 v8",
            "skill_router_v1": "Skill 路由编译 v1",
            "skill_router_v2": "Skill 路由编译 v2",
            "skill_router_v3": "Skill 路由编译 v3",
            "skill_router_v4": "Skill 路由编译 v4",
        },
    ),
)
