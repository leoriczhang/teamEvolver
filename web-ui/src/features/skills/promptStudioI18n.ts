import { useEffect, useState } from "react";

export type StudioLang = "zh" | "en";

const STORAGE_KEY = "teamEvolver.promptStudioLang";
const LANG_EVENT = "console-prompt-studio-lang-changed";

export function getStudioLang(): StudioLang {
  try {
    return window.localStorage.getItem(STORAGE_KEY) === "en" ? "en" : "zh";
  } catch {
    return "zh";
  }
}

export function setStudioLang(lang: StudioLang): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, lang);
  } catch {
    // localStorage unavailable (private mode etc.) — language still applies for this page.
  }
  window.dispatchEvent(new Event(LANG_EVENT));
}

export function useStudioLang(): [StudioLang, (lang: StudioLang) => void] {
  const [lang, setLang] = useState<StudioLang>(getStudioLang);
  useEffect(() => {
    const sync = () => setLang(getStudioLang());
    window.addEventListener(LANG_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(LANG_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);
  return [lang, setStudioLang];
}

/** Chinese → English dictionary for the Prompt Studio page. */
export const STUDIO_EN: Record<string, string> = {
  "Skills 自进化链路": "Skills evolution chain",
  "从会话入库到发布回流的完整闭环：每个色框代表一个作用域，可单独聚焦；点击任意 LLM 节点直接编辑该阶段的 Prompt 与参数。":
    "The full loop from session ingestion to publish feedback: each colored frame is one scope you can focus on its own; click any LLM node to edit that stage's Prompt and parameters directly.",
  "刷新": "Refresh",
  "模拟运行": "Simulate run",
  "运行中…": "Running…",
  "作用域": "Scope",
  "节点类型": "Node type",
  "发布回流 · 闭环": "Publish feedback · loop closed",
  "发布后的 Skill 新版本成为下一轮基线；后续会话继续入库、分析，进入下一轮进化。":
    "The published Skill version becomes the next baseline; new sessions keep arriving, getting analyzed and feeding the next round.",
  "发布即更新线上版本": "Publish updates the live version",
  "回放记录可追溯": "Replay records are traceable",
  "可编辑 Prompt": "Editable Prompts",
  "已改": "Edited",
  "暂无 prompt。": "No prompts yet.",
  "测试数据源": "Test data source",
  "选择真实 Session": "Select a real Session",
  "当前阶段测试会使用该 Session 构造真实 User Message。":
    "Testing this stage uses this Session to build the real User Message.",
  "Prompt 编辑器": "Prompt editor",
  "选择左侧一个 prompt 开始查看与编辑。": "Pick a prompt on the left to view and edit.",
  "自定义": "Custom",
  "默认": "Default",
  "未保存": "Unsaved",
  "返回编辑": "Back to editor",
  "对照默认": "Compare default",
  "恢复该阶段默认文本和模型设置": "Restore stage default text and model settings",
  "版本名称": "Version name",
  "保存中…": "Saving…",
  "保存并选用版本": "Save & select version",
  "保存并生效": "Save & apply",
  "当前选用版本：": "Selected version: ",
  "当前生效版本：": "Active version: ",
  "修改当前版本名称": "Rename active version",
  "当前生效版本名称": "Active version name",
  "保存名称": "Save name",
  "取消": "Cancel",
  "内置默认": "Built-in default",
  "查看版本": "View version",
  "内置默认（随系统升级更新）": "Built-in default (updates with releases)",
  "使用此版本": "Use this version",
  "使用内置默认": "Use built-in default",
  "仅预览。切换只影响新任务；编辑区仍是当前生效版本。":
    "Preview only. Switching affects new tasks; the editor still shows the active version.",
  "提示词正文": "Prompt text",
  "模型与采样": "Model & sampling",
  "过程参数": "Process parameters",
  "当前账号不是管理员，只能查看 prompt，无法保存或测试。":
    "This account is not an admin; prompts are read-only.",
  "实体引用规则": "Entity reference rules",
  "实体引用规则（运行时自动附加）": "Entity reference rules (auto-appended at runtime)",
  "共享提示词（可编辑）": "Shared prompt (editable)",
  "当前 System Prompt（可编辑）": "Current System Prompt (editable)",
  "支持 Markdown 结构；变量用": "Markdown supported; use",
  "占位": "as variable placeholders",
  "· 输入变量": "· Input variables",
  "继承租户默认模型": "Inherits tenant default model",
  "独立 Key": "Dedicated key",
  "继承租户 Key": "Inherits tenant key",
  "支持共享块 __…__": "Supports shared blocks __…__",
  "查看拼装后的提示词": "View assembled prompt",
  "该阶段使用集中配置：模型与采样参数由租户统一管理，此处仅可查看与编辑 Prompt 正文。":
    "This stage uses centralized settings: model and sampling are managed by the tenant; only the Prompt text can be viewed and edited here.",
  "阶段模型": "Stage model",
  "留空继承全局模型": "Leave empty to inherit the global model",
  "留空继承租户默认 Base URL": "Leave empty to inherit tenant default Base URL",
  "（已配置，留空保留）": " (configured; leave empty to keep)",
  "输入新值替换阶段 Key": "Enter a new value to replace the stage key",
  "留空继承租户默认 Key": "Leave empty to inherit tenant default key",
  "清除阶段 Key，改为继承租户默认 Key": "Clear stage key and inherit tenant default key",
  "最大输出 Token": "Max output tokens",
  "当前配置模式下没有可编辑的过程参数。": "No editable process parameters in the current configuration mode.",
  "默认 Prompt": "Default Prompt",
  "当前 Prompt（编辑区）": "Current Prompt (editor)",
  "用默认覆盖编辑区": "Overwrite editor with default",
  "测试运行（真实输入/输出，非黑盒）": "Test run (real input/output, not a black box)",
  "已从左侧选择测试数据": "Test data selected on the left",
  "请在左侧选择测试数据": "Select test data on the left",
  "用当前编辑内容测试": "Test with current edits",
  "使用编辑区的 prompt（不必先保存）+ 所选会话，调用进化模型返回真实结果。":
    "Uses the editor prompt (no need to save first) + the selected session, calling the evolution model for a real result.",
  "① System Prompt（实际下发）": "① System Prompt (sent)",
  "② User 消息（由会话构造）": "② User message (built from session)",
  "③ 模型输出": "③ Model output",
  "循环轮次：": "Rounds:",
  "选择会话后点击「测试」，即可看到该阶段实际的 system prompt、user 输入和模型输出。":
    "Select a session and click Test to see the real system prompt, user input and model output for this stage.",
  "链路加载中…": "Loading pipeline…",
  "暂无链路节点。": "No pipeline nodes.",
  "分析完成": "Analysis complete",
  "按条件分流": "Conditional routing",
  "验证或发布": "Validate or publish",
  "技能进化与测试集并行": "Skill evolution and test sets run in parallel",
  "条件": "Conditional",
  "汇合": "Join",
  "路由 · 不调模型": "Routing · no model call",
  "门禁 · 等待/校验": "Gate · wait / check",
  "模型处理": "Model call",
  "IO · 接入/写出": "IO · ingest / write",
  "编辑 Prompt →": "Edit →",
  "（空）": "(empty)",
  "自动提炼": "Auto distill",
  "手动提炼": "Manual distill",
  "沿用进化开关": "Follows evolution toggle",
  "自动触发": "Auto trigger",
  "手动触发": "Manual trigger",
  "按租户配置": "Per tenant settings",
  "随技能进化并行": "Parallel with skill evolution",
  "该阶段过程参数": "Stage process parameters",
  "这些参数与当前 Prompt 属于同一阶段，点击“保存并生效”时一起持久化。":
    "These parameters belong to the same stage as the current Prompt and are persisted together when you click “Save & apply”.",
  "该阶段没有独立过程参数，只使用上方模型采样参数。":
    "This stage has no separate process parameters and uses only the model sampling parameters above.",
  "每轮会话上限": "Max sessions per round",
  "最少独立会话数": "Min independent sessions",
  "最少不同用户数": "Min distinct users",
  "进化触发方式": "Evolution trigger mode",
  "仅手动触发": "Manual only",
  "定时自动触发": "Scheduled auto trigger",
  "自动触发间隔（秒）": "Auto trigger interval (s)",
  "经验提炼触发方式": "Experience distillation trigger",
  "沿用进化的自动开关": "Follow evolution auto toggle",
  "仅手动提炼": "Manual only",
  "独立定时提炼": "Independent scheduled distillation",
  "自动经验提炼间隔（秒）": "Auto distillation interval (s)",
  "允许删除 Bundle 文件": "Allow deleting bundle files",
  "Prompt 总预算": "Total Prompt budget",
  "单文件编辑上限": "Per-file edit limit",
  "自动提交验证": "Auto submit for validation",
  "验证通过后": "After validation passes",
  "必须人工审核发布": "Manual review before publish",
  "自动发布": "Auto publish",
  "阶段配置已保存并生效": "Stage settings saved and applied",
  "保存 prompt 失败": "Failed to save prompt",
  "版本名称已保存": "Version name saved",
  "版本改名失败": "Rename failed",
  "已恢复阶段默认配置": "Stage defaults restored",
  "已切换生效版本": "Active version switched",
  "切换失败，请重新载入阶段后重试": "Switch failed; reload the stage and retry",
  "无法测试": "Cannot test",
  "请先选择一个会话作为测试输入": "Select a session as test input first",
  "测试完成": "Test completed",
  "已返回真实的 system / user / 输出": "Returned the real system / user / output",
  "prompt 测试失败": "Prompt test failed",
  "加载测试 Session 失败": "Failed to load test Sessions",
  "加载进化过程参数失败": "Failed to load evolution process parameters",
  "分支视图已调整 · 点击「模拟运行」按新路径演示": "Branch view changed · click Simulate run to preview the new path",
  "闭环完成 · 已发布并等待下一批会话回流": "Loop complete · published and waiting for the next batch of sessions",
  "待运行 · 点击「模拟运行」看闭环": "Idle · click Simulate run to preview the loop",
  "这些参数与当前 Prompt 属于同一阶段，点击「保存并生效」时一起持久化。链路图上的分支开关只控制视图聚焦与模拟路径；实际执行由触发方式与过程参数决定。":
    "These parameters belong to the same stage as the current Prompt and are persisted together when you click “Save & apply”. Branch toggles on the chain only control view focus and the simulation path; actual execution follows trigger mode and process parameters.",
};

export function studioT(lang: StudioLang, zh: string): string {
  if (lang !== "en") return zh;
  return STUDIO_EN[zh] ?? zh;
}

type ScopeZh = { name: string; text: string; tag: string };

const SCOPE_EN: Record<string, { name: string; short: string; text: string; tag: string }> = {
  intake: {
    name: "Ingest & Analysis",
    short: "Ingest & Analysis",
    text: "Scope: every ingested session must pass through",
    tag: "Required",
  },
  group: {
    name: "Group & Route",
    short: "Group & Route",
    text: "Scope: group by referenced/injected Skill and decide which branches run",
    tag: "Required",
  },
  experience: {
    name: "Experience branch",
    short: "Experience",
    text: "Scope: only writes Markdown under references/experience/; lightweight check then direct publish",
    tag: "Independent job",
  },
  skill: {
    name: "Skill evolution branch",
    short: "Skill evolution",
    text: "Scope: edits SKILL.md and Skill bundle files; picks evolve / create per group",
    tag: "Per group",
  },
  dataset: {
    name: "Test-set branch",
    short: "Test sets",
    text: "Scope: only generates replay cases and Checklist; never reads this round's candidates or edits Skills",
    tag: "Parallel",
  },
  publish: {
    name: "Validation & publishing",
    short: "Validation & publishing",
    text: "Scope: True Replay, Checklist judge and publish; failures go to manual review",
    tag: "Gate",
  },
  other: {
    name: "Other stages",
    short: "Other stages",
    text: "Scope: tenant custom or extension stages",
    tag: "Extension",
  },
};

export function scopeTexts(scope: string, lang: StudioLang, zh: ScopeZh): { name: string; short: string; text: string; tag: string } {
  if (lang === "en") {
    return SCOPE_EN[scope] ?? { name: zh.name, short: zh.name, text: zh.text, tag: zh.tag };
  }
  return { name: zh.name, short: zh.name.replace(/分支$/, ""), text: zh.text, tag: zh.tag };
}

const PROMPT_GROUP_EN: Record<string, string> = {
  intake: "Ingest & Analysis",
  group: "Group & routing",
  experience: "Experience",
  skill: "Skill evolution",
  dataset: "Test sets & history",
  publish: "Validation & publishing",
  other: "Other stages",
};

export function groupLabel(scope: string, lang: StudioLang, zh: string): string {
  return lang === "en" ? (PROMPT_GROUP_EN[scope] ?? zh) : zh;
}

const KIND_EN: Record<string, string> = { io: "IO", llm: "LLM", logic: "Logic", gate: "Gate" };

export function kindLabel(kind: string, lang: StudioLang, zh: string): string {
  return lang === "en" ? (KIND_EN[kind] ?? zh) : zh;
}

const NODE_EN: Record<string, { label: string; description: string }> = {
  ingest: {
    label: "Ingest",
    description: "Sessions enter merged analysis via /ingest_session or Langfuse pull.",
  },
  analyze_session: {
    label: "Analyze (classify + summarize + score)",
    description: "Each Session completes value classification, trace summary and session scoring before archival.",
  },
  analyze_trace_badcase: {
    label: "Trace-level full analysis",
    description: "Analyze each trace in the session and save the results with the Session.",
  },
  group: {
    label: "Group by Skill",
    description: "Group sessions by referenced/injected Skill; sessions without a Skill go to the no-skill bucket.",
  },
  distill_experience: {
    label: "Distill experience",
    description: "An independent job distills and merges experience into the same Skill candidate; formal evolution can read already distilled experience.",
  },
  review_experience: {
    label: "Review experience",
    description: "When the on-demand entry exists and only experience Markdown changed, run a lightweight check and manual publish.",
  },
  evolve_skill: {
    label: "Evolve Skill",
    description: "For an existing Skill: decide improve/optimize_description/create/skip from session evidence.",
  },
  create_skill: {
    label: "Create Skill",
    description: "For the no-skill bucket: decide whether a reusable pattern exists and create a new Skill.",
  },
  merge: {
    label: "Merge",
    description: "When two evolution versions of the same Skill conflict, merge them into a better version.",
  },
  dataset_synthesis: {
    label: "Dataset Synthesis",
    description: "Runs in parallel with skill evolution on the same Sessions and cross-cycle Evidence; generates test sets independently without reading this round's candidates.",
  },
  validate: {
    label: "Validate (True Replay)",
    description: "Waits for both the candidate Skill and test sets, then runs True Replay, checks the Checklist and compares rounds, tool calls and tokens.",
  },
  replay_checklist: {
    label: "Checklist judge",
    description: "Judges each Checklist item from the reply, tool trace and real workspace artifacts.",
  },
  publish: {
    label: "Publish",
    description: "Passing candidates are written to the Skill library and synced to the cloud; failures go to manual review.",
  },
};

export function nodeLabel(node: { id: string; label: string }, lang: StudioLang): string {
  if (lang !== "en") return node.label;
  return NODE_EN[node.id]?.label ?? node.label;
}

export function nodeDescription(node: { id: string; label: string; description?: string }, lang: StudioLang): string {
  if (lang !== "en") return node.description || node.label;
  return NODE_EN[node.id]?.description ?? node.description ?? node.label;
}
