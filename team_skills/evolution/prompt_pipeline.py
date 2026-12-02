"""Prompt evolution stages exposed by the shared stage editor."""


def editor_default():
    from team_skills.execution.planner import SYSTEM

    return SYSTEM


def dataset_default():
    from team_replay.datasets.synthesis import _SYNTHESIZE_SYSTEM

    return _SYNTHESIZE_SYSTEM


STAGES = {
    "evolve_prompt": {
        "id": "evolve_prompt",
        "label": "Prompt 与上下文候选编辑",
        "module": "team_skills.execution.planner",
        "symbol": "SYSTEM",
        "resolver": editor_default,
        "injects_shared_blocks": False,
        "temperature": 0.2,
        "max_tokens": 16384,
        "variables": ["冻结的业务 Prompt 与上下文组件", "原始 Session Evidence", "已有候选及 Replay 反馈"],
        "description": "基于原始 Evidence 诊断并编辑业务组件。运行时附加工具协议及适用的变量、证据规则。",
    },
    "prompt_dataset_synthesis": {
        "id": "prompt_dataset_synthesis",
        "label": "Prompt 测试集生成",
        "module": "team_replay.datasets.synthesis",
        "symbol": "_SYNTHESIZE_SYSTEM",
        "resolver": dataset_default,
        "injects_shared_blocks": False,
        "temperature": 0.3,
        "max_tokens": 16384,
        "variables": ["{case_count}", "{min_requirements}", "{max_requirements}",
                      "冻结的业务执行配置", "跨 Session 原始 Evidence 和请求锚点"],
        "description": ("依据当前业务 Agent 的原始 Evidence 独立生成 Replay Case。"
                        "首次保存前继承既有测试集阶段覆盖，运行时附加请求锚点和变量绑定契约。"),
    },
}

PROMPT_IDS = ("analyze_session", "analyze_trace_badcase", "evolve_prompt",
              "prompt_dataset_synthesis", "replay_checklist")

GRAPH = {
    "nodes": [
        {"id": "ingest", "label": "会话接入", "kind": "io",
         "description": "按租户接入 Session，并保留业务 Agent 与执行配置的来源信息。"},
        {"id": "analyze_session", "label": "会话分析", "kind": "llm", "prompt_id": "analyze_session",
         "description": "分析当前目标的价值、表现和原始 Evidence。与 Skill 进化共用此阶段。"},
        {"id": "analyze_trace_badcase", "label": "Trace 增量分析", "kind": "llm",
         "prompt_id": "analyze_trace_badcase", "description": "定位新增或更新 Trace 中的问题。"},
        {"id": "group", "label": "业务 Agent 匹配", "kind": "logic",
         "description": "核对所选执行配置、原始 Prompt 和上下文注入信息，按业务 Agent 选取 Evidence。"},
        {"id": "evolve_prompt", "label": "Prompt 与上下文候选编辑", "kind": "llm",
         "prompt_id": "evolve_prompt", "parallel_group": "evidence_generation", "branch": "prompt",
         "description": "诊断、读取原文、暂存组件编辑并提交候选。"},
        {"id": "prompt_dataset_synthesis", "label": "测试集生成", "kind": "llm",
         "prompt_id": "prompt_dataset_synthesis", "parallel_group": "evidence_generation", "branch": "dataset",
         "description": "从同一批原始 Evidence 独立生成测试集。"},
        {"id": "validate", "label": "True Replay", "kind": "gate", "join": "all",
         "description": "在相同案例和冻结变量下执行 Baseline 与 Candidate。"},
        {"id": "replay_checklist", "label": "Checklist 裁判", "kind": "llm",
         "prompt_id": "replay_checklist", "conditional": True,
         "description": "Checklist 与效率模式下，按实际轨迹判断完成情况。"},
        {"id": "evaluate", "label": "业务 Agent 评判", "kind": "gate",
         "conditional": True,
         "description": "外部评分模式下，按当前业务 Agent 的评判策略比较两分支，记录冻结的配置和结果。"},
        {"id": "publish", "label": "审阅与发布", "kind": "io",
         "description": "审阅候选组合及验证结果，发布通过门禁的 Prompt 与上下文版本。"},
    ],
    "edges": [
        {"from": "ingest", "to": "analyze_session"},
        {"from": "analyze_session", "to": "analyze_trace_badcase"},
        {"from": "analyze_session", "to": "group"},
        {"from": "group", "to": "evolve_prompt"},
        {"from": "group", "to": "prompt_dataset_synthesis"},
        {"from": "evolve_prompt", "to": "validate"},
        {"from": "prompt_dataset_synthesis", "to": "validate"},
        {"from": "validate", "to": "replay_checklist"},
        {"from": "replay_checklist", "to": "publish"},
        {"from": "validate", "to": "evaluate"},
        {"from": "evaluate", "to": "publish"},
    ],
}
