"""Additional independently invoked system prompts in the Skill evolution flow."""
from teamEvolver.prompts.experience import distillation, maintenance
from teamEvolver.prompts.ma import evolution as ma
from teamEvolver.prompts.replay import templates
from teamEvolver.prompts.sessions import analysis
from teamEvolver.prompts.shared import evidence
from teamEvolver.prompts.skills import evolution, failure_repair, methodology

STAGES = [
    ("ma_prompt_evolve", "MA 指令 · 生成改进建议", ma, "SYSTEM_PROMPT_EVOLUTION"),
    ("ma_prompt_normalize", "MA 指令 · 规范结构", ma, "SYSTEM_PROMPT_NORMALIZATION"),
    ("ma_prompt_review", "MA 指令 · 复核规范结果", ma, "SYSTEM_PROMPT_NORMALIZATION_REVIEW"),
    ("evidence_summary", "证据分块摘要", evidence, "EVIDENCE_SYSTEM"),
    ("session_split", "会话话题切分", analysis, "SPLIT_SYSTEM_PROMPT"),
    ("experience_approval", "经验 · 用户认可信号", distillation, "ASSESS_USER_APPROVAL"),
    ("experience_auto", "经验 · 自动提炼", distillation, "AUTO_DISTILL"),
    ("experience_manual", "经验 · 手动提炼", distillation, "MANUAL_DISTILL"),
    ("experience_rewrite", "经验 · 改写", maintenance, "REWRITE"),
    ("experience_merge", "经验 · 主题合并", maintenance, "MERGE_EXPERIENCE_TOPICS"),
    ("experience_compose", "经验 · 主题撰写", maintenance, "COMPOSE_TOPIC"),
    ("experience_rescan", "经验 · 主题复查", maintenance, "RESCAN_EXPERIENCE_TOPICS"),
    ("experience_review", "经验 · 主题审核", maintenance, "REVIEW_TOPIC"),
    ("method_extract", "做法 · 提取信号", methodology, "EXTRACT"),
    ("method_cluster", "做法 · 聚类", methodology, "CLUSTER"),
    ("candidate_assess", "候选评估", evolution, "ASSESSMENT_SYSTEM"),
    ("failure_repair", "源文件修复", failure_repair, "OWNED_FAILURE_SYSTEM"),
    ("historical_admission", "历史交付判断", templates, "HISTORICAL_DELIVERY_ADMISSION_SYSTEM"),
    ("historical_checklist", "历史 Checklist 生成", templates, "HISTORICAL_CHECKLIST_SYSTEM"),
    ("historical_separation", "历史 Checklist 拆分", templates, "HISTORICAL_CHECKLIST_SEPARATION_SYSTEM"),
    ("replay_input", "回放输入契约", templates, "INPUT_CONTRACT_SYSTEM"),
    ("replay_feedback", "回放用户反馈", templates, "FEEDBACK_SYSTEM"),
    ("replay_disclosure", "回放条件披露", templates, "JUDGE_DISCLOSURE_SYSTEM"),
    ("replay_extract", "回放证据提取", templates, "EXTRACT_SYSTEM"),
]
