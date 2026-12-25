import { api } from "@/api/client";
import { runSkillCommand } from "@/features/skills/api/skillJobs";
import { Empty, Panel, Pill, Term } from "@/components/common";
import { Button } from "@/components/ui/button";
import { type UserProfile } from "@/features/admin/api/client";
import { type EvolveProcessSettings, type PipelineGraph, type PipelineNode, type PromptDetail, type PromptStudioSession, type PromptSummary, type PromptTestResult } from "@/features/skills/api/client";
import { GLOSSARY } from "@/lib/glossary";
import { DEFAULT_MODEL_OUTPUT_TOKENS } from "@/lib/modelDefaults";
import { toastErr, toastOk } from "@/lib/toast";
import { cn } from "@/lib/utils";
import { type CSSProperties, useCallback, useEffect, useMemo, useRef, useState } from "react";
import EvolutionBatch from "./EvolutionBatch";
import EvolutionBlacklistControls, { BLACKLIST_STAGE } from "./EvolutionBlacklistControls";
import "./promptStudio.css";
import { groupLabel, kindLabel, nodeDescription, nodeLabel, scopeTexts, studioT, useStudioLang, type StudioLang } from "./promptStudioI18n";

const KIND_LABEL: Record<PipelineNode["kind"], string> = {
  io: "IO",
  llm: "LLM",
  logic: "逻辑",
  gate: "门禁",
};

type ScopeKey = "intake" | "group" | "experience" | "skill" | "dataset" | "publish" | "other";

const SCOPE_META: Record<ScopeKey, { name: string; color: string; text: string; branch?: boolean; tag: string }> = {
  intake: { name: "接入与分析", color: "#2f6fed", text: "作用范围：所有入库会话，每个 Session 必经", tag: "必选" },
  group: { name: "分组分流", color: "#4c5bd4", text: "作用范围：按被引用/注入的 Skill 分组，决定进入哪些分支", tag: "必选" },
  experience: { name: "参考经验分支", color: "#0f9d7a", text: "作用范围：只写 references/experience/ 下的经验；轻量检查后可直接发布", branch: true, tag: "独立任务" },
  skill: { name: "技能进化分支", color: "#7b5ce0", text: "作用范围：改 SKILL.md 与技能包文件；按分组选择 evolve / create 路径", branch: true, tag: "按分组" },
  dataset: { name: "测试集分支", color: "#c07a12", text: "作用范围：只生成回放用例与 Checklist，不读取本轮候选、不改技能", branch: true, tag: "并行" },
  publish: { name: "验证与发布", color: "#d0476f", text: "作用范围：真回放、Checklist 裁判与发布；未通过转人工复核", tag: "门禁" },
  other: { name: "其他阶段", color: "#64748b", text: "作用范围：租户自定义或扩展阶段", tag: "扩展" },
};

const STAGE_SCOPE: Record<string, ScopeKey> = {
  ingest: "intake",
  analyze_session: "intake",
  analyze_trace_badcase: "intake",
  group: "group",
  distill_experience: "experience",
  review_experience: "experience",
  experience_approval: "experience",
  experience_auto: "experience",
  experience_manual: "experience",
  experience_rewrite: "experience",
  experience_merge: "experience",
  experience_compose: "experience",
  experience_rescan: "experience",
  experience_review: "experience",
  evolve_skill: "skill",
  create_skill: "skill",
  merge: "skill",
  method_extract: "skill",
  method_cluster: "skill",
  dataset_synthesis: "dataset",
  historical_admission: "dataset",
  historical_checklist: "dataset",
  historical_separation: "dataset",
  validate: "publish",
  publish: "publish",
  replay_checklist: "publish",
  candidate_assess: "publish",
  failure_repair: "publish",
  replay_input: "publish",
  replay_feedback: "publish",
  replay_disclosure: "publish",
  replay_extract: "publish",
};

function scopeOfNode(node: PipelineNode): ScopeKey {
  if (node.branch === "skill") return "skill";
  if (node.branch === "dataset") return "dataset";
  return STAGE_SCOPE[node.id] || "other";
}

function scopeOfStage(stageId: string): ScopeKey {
  return STAGE_SCOPE[stageId] || "other";
}

const BRANCH_SCOPES = ["experience", "skill", "dataset"] as const;
type BranchScope = (typeof BRANCH_SCOPES)[number];

const SIM_ORDER = [
  "ingest",
  "analyze_session",
  "analyze_trace_badcase",
  "group",
  "distill_experience",
  "review_experience",
  "evolve_skill",
  "create_skill",
  "merge",
  "dataset_synthesis",
  "validate",
  "replay_checklist",
  "publish",
];

const PROMPT_GROUP_LABEL: Record<ScopeKey, string> = {
  intake: "接入与分析",
  group: "分组与路由",
  experience: "参考经验",
  skill: "技能进化",
  dataset: "测试集与历史",
  publish: "验证与发布",
  other: "其他阶段",
};
const PROMPT_GROUP_ORDER: ScopeKey[] = ["intake", "group", "experience", "skill", "dataset", "publish", "other"];

interface StageRuntimeDraft {
  base_url: string;
  model: string;
  api_key: string;
  clear_api_key: boolean;
  temperature: number;
  max_tokens: number;
}

export default function PromptStudioView({
  active,
  user,
  centralizedSettings = false,
}: {
  active: boolean;
  user?: UserProfile | null;
  centralizedSettings?: boolean;
}) {
  const isAdmin = user?.role === "admin";
  const [lang, changeLang] = useStudioLang();
  const [graph, setGraph] = useState<PipelineGraph | null>(null);
  const [prompts, setPrompts] = useState<PromptSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [detail, setDetail] = useState<PromptDetail | null>(null);
  const [draft, setDraft] = useState<string>("");
  const [versionName, setVersionName] = useState<string | null>(null);
  const [inlineName, setInlineName] = useState<string | null>(null);
  const [previewVersion, setPreviewVersion] = useState(0);
  const detailRequest = useRef(0);
  const [runtimeDraft, setRuntimeDraft] = useState<StageRuntimeDraft>({
    base_url: "",
    model: "",
    api_key: "",
    clear_api_key: false,
    temperature: 0.3,
    max_tokens: DEFAULT_MODEL_OUTPUT_TOKENS,
  });
  const [processSettings, setProcessSettings] = useState<EvolveProcessSettings | null>(null);
  const [savedProcessSettings, setSavedProcessSettings] = useState("");
  const [sessions, setSessions] = useState<PromptStudioSession[]>([]);
  const [testSession, setTestSession] = useState<string>("");
  const [testResult, setTestResult] = useState<PromptTestResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [graphError, setGraphError] = useState("");
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [previewRevision, setPreviewRevision] = useState(0);
  const [tab, setTab] = useState<"text" | "model" | "process" | "diff">("text");
  const [branchFocus, setBranchFocus] = useState<Record<BranchScope, boolean>>({
    experience: true,
    skill: true,
    dataset: true,
  });
  const [simNode, setSimNode] = useState("");
  const [simDone, setSimDone] = useState<string[]>([]);
  const [simStatus, setSimStatus] = useState<{ kind: "idle" | "changed" | "running" | "done"; index?: number; total?: number; nodeId?: string }>({ kind: "idle" });
  const [simRunning, setSimRunning] = useState(false);
  const simTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const loaded = useRef(false);

  useEffect(() => () => {
    if (simTimer.current) clearTimeout(simTimer.current);
  }, []);

  const loadDetail = useCallback(async (stageId: string) => {
    const seq = ++detailRequest.current;
    try {
      const d = await api<PromptDetail>(`/api/skill-evolution/prompts/${stageId}`);
      if (seq !== detailRequest.current) return;
      setInlineName(null);
      setDetail(d);
      setPreviewVersion(d.active_version);
      setVersionName(null);
      setDraft(d.effective_prompt);
      setRuntimeDraft({
        base_url: d.base_url || "",
        model: d.model || "",
        api_key: "",
        clear_api_key: false,
        temperature: Number(d.temperature ?? d.default_temperature ?? 0.3),
        max_tokens: Number(d.max_tokens || d.default_max_tokens || DEFAULT_MODEL_OUTPUT_TOKENS),
      });
      setTestResult(null);
    } catch (e: any) {
      toastErr("加载 prompt 详情失败", e.message);
    }
  }, []);

  const refresh = useCallback(async () => {
    setLoading(true);
    setGraphError("");
    try {
      const [graphResult, promptsResult, sessionsResult, processResult] = await Promise.allSettled([
        api<PipelineGraph>("/api/skill-evolution/pipeline"),
        api<{ prompts: PromptSummary[] }>("/api/skill-evolution/prompts"),
        api<{ sessions: PromptStudioSession[] }>("/api/skill-evolution/session-samples?limit=50"),
        api<EvolveProcessSettings>("/api/skill-evolution/settings"),
      ]);

      if (graphResult.status === "fulfilled") {
        setGraph(graphResult.value);
      } else {
        const message = graphResult.reason?.message || String(graphResult.reason);
        setGraph(null);
        setGraphError(message);
        toastErr("加载自进化链路失败", message);
      }

      const nextPrompts = promptsResult.status === "fulfilled"
        ? promptsResult.value.prompts || []
        : [];
      setPrompts(nextPrompts);
      if (promptsResult.status === "rejected") {
        toastErr(
          "加载 Prompt 列表失败",
          promptsResult.reason?.message || String(promptsResult.reason),
        );
      }

      if (sessionsResult.status === "fulfilled") {
        setSessions(sessionsResult.value.sessions || []);
        if (!testSession && sessionsResult.value.sessions?.length) {
          setTestSession(sessionsResult.value.sessions[0].session_id);
        }
      } else {
        setSessions([]);
        toastErr(
          studioT(lang, "加载测试 Session 失败"),
          sessionsResult.reason?.message || String(sessionsResult.reason),
        );
      }

      if (processResult.status === "fulfilled") {
        setProcessSettings(processResult.value);
        setSavedProcessSettings(JSON.stringify(processResult.value));
      } else {
        setProcessSettings(null);
        setSavedProcessSettings("");
        toastErr(
          studioT(lang, "加载进化过程参数失败"),
          processResult.reason?.message || String(processResult.reason),
        );
      }

      if (!selectedId && nextPrompts.length) {
        const first = nextPrompts[0].id;
        setSelectedId(first);
        await loadDetail(first);
      }
    } finally {
      setLoading(false);
    }
  }, [selectedId, testSession, loadDetail]);

  useEffect(() => {
    if (active && !loaded.current) {
      loaded.current = true;
      refresh();
    }
  }, [active, refresh]);

  async function selectPrompt(stageId: string) {
    if (saving) return;
    setSelectedId(stageId);
    setDetail(null);
    setTab("text");
    await loadDetail(stageId);
  }

  async function save() {
    if (!isAdmin || !detail) return;
    setSaving(true);
    try {
      let revision = detail.revision;
      if (processSettings && processDirty) {
        const previous: EvolveProcessSettings = JSON.parse(savedProcessSettings);
        const changed = (group: "evolve" | "validation") => {
          const prevGroup = previous[group] || {};
          const nextGroup = processSettings[group] || {};
          return Object.fromEntries(
            Object.entries(nextGroup).filter(([key, value]) =>
              JSON.stringify(value) !== JSON.stringify(prevGroup[key])),
          );
        };
        const savedProcess = await api<EvolveProcessSettings>("/api/skill-evolution/settings", {
          method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ revision: previous.revision, evolve: changed("evolve"), validation: changed("validation") }),
        });
        setProcessSettings(savedProcess);
        revision = savedProcess.revision ?? revision;
        setSavedProcessSettings(JSON.stringify(savedProcess));
        setPreviewRevision(v => v + 1);
      }
      const path = `/api/skill-evolution/prompts/${detail.id}`;
      const d = await api<PromptDetail>(path, promptDirty ? {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ expected_revision: revision,
          ...(draft !== detail.effective_prompt ? { prompt: draft } : {}),
          ...(bodyChanged || renaming ? { version_name: resolvedName } : {}),
          ...(!centralizedSettings && !detail.text_only && runtimeDraft) }),
      } : undefined);
      if (promptDirty && processSettings) {
        const savedProcess = await api<EvolveProcessSettings>("/api/skill-evolution/settings");
        setProcessSettings(savedProcess);
        setSavedProcessSettings(JSON.stringify(savedProcess));
      }
      setDetail(d);
      setVersionName(null);
      setPreviewVersion(d.active_version);
      setDraft(d.effective_prompt);
      setRuntimeDraft({
        base_url: d.base_url || "",
        model: d.model || "",
        api_key: "",
        clear_api_key: false,
        temperature: Number(d.temperature ?? d.default_temperature ?? 0.3),
        max_tokens: Number(d.max_tokens || d.default_max_tokens || DEFAULT_MODEL_OUTPUT_TOKENS),
      });
      toastOk(studioT(lang, "阶段配置已保存并生效"), centralizedSettings ? undefined : "Prompt, model and process parameters updated");
      // Refresh list so the override badge updates.
      const p = await api<{ prompts: PromptSummary[] }>("/api/skill-evolution/prompts");
      setPrompts(p.prompts || []);
      const g = await api<PipelineGraph>("/api/skill-evolution/pipeline");
      setGraph(g);
    } catch (e: any) {
      toastErr(studioT(lang, "保存 prompt 失败"), e.message);
    } finally {
      setSaving(false);
    }
  }

  async function renameActive() {
    const name = inlineName?.trim();
    if (!isAdmin || !detail?.active_version || !name || saving || name === activeName) return;
    setSaving(true);
    try {
      const d = await api<PromptDetail>(`/api/skill-evolution/prompts/${detail.id}`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ expected_revision: detail.revision, version_name: name }),
      });
      setDetail(d);
      setInlineName(null);
      if (!bodyChanged) setVersionName(null);
      // The rename shares a revision with process settings. Keep any pending edits.
      const previous = savedProcessSettings && JSON.parse(savedProcessSettings);
      if (previous && previous.revision === detail.revision) {
        setSavedProcessSettings(JSON.stringify({ ...previous, revision: d.revision }));
        setProcessSettings(p => p && { ...p, revision: d.revision });
      }
      toastOk(studioT(lang, "版本名称已保存"), `v${d.active_version} · ${name}`);
    } catch (e: any) {
      toastErr(studioT(lang, "版本改名失败"), e.message);
    } finally {
      setSaving(false);
    }
  }

  async function switchVersion(resetSettings = false) {
    if (!isAdmin || !detail) return;
    setSaving(true);
    try {
      const path = `/api/skill-evolution/prompts/${detail.id}`;
      const d = await api<PromptDetail>(resetSettings ? `${path}/reset` : path, {
        method: resetSettings ? "POST" : "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(resetSettings ? { expected_revision: detail.revision }
          : { use_version: previewVersion, expected_revision: detail.revision }),
      });
      setDetail(d);
      setPreviewVersion(d.active_version);
      setVersionName(null);
      setDraft(d.effective_prompt);
      setRuntimeDraft({
        base_url: d.base_url || "",
        model: d.model || "",
        api_key: "",
        clear_api_key: false,
        temperature: Number(d.temperature ?? d.default_temperature ?? 0.3),
        max_tokens: Number(d.max_tokens || d.default_max_tokens || DEFAULT_MODEL_OUTPUT_TOKENS),
      });
      if (processSettings) {
        const savedProcess = await api<EvolveProcessSettings>("/api/skill-evolution/settings");
        setProcessSettings(savedProcess);
        setSavedProcessSettings(JSON.stringify(savedProcess));
      }
      toastOk(studioT(lang, resetSettings ? "已恢复阶段默认配置" : "已切换生效版本"), nodeLabel({ id: detail.id, label: detail.label }, lang));
      const p = await api<{ prompts: PromptSummary[] }>("/api/skill-evolution/prompts");
      setPrompts(p.prompts || []);
      const g = await api<PipelineGraph>("/api/skill-evolution/pipeline");
      setGraph(g);
    } catch (e: any) {
      toastErr(studioT(lang, "切换失败，请重新载入阶段后重试"), e.message);
    } finally {
      setSaving(false);
    }
  }

  async function runTest() {
    if (!detail) return;
    if (!testSession) {
      toastErr(studioT(lang, "无法测试"), studioT(lang, "请先选择一个会话作为测试输入"));
      return;
    }
    setTesting(true);
    setTestResult(null);
    try {
      const result = await runSkillCommand<PromptTestResult>(`/api/skill-evolution/prompts/${detail.id}/test`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: testSession, prompt: draft }),
      });
      setTestResult(result);
      toastOk(studioT(lang, "测试完成"), studioT(lang, "已返回真实的 system / user / 输出"));
    } catch (e: any) {
      toastErr(studioT(lang, "prompt 测试失败"), e.message);
    } finally {
      setTesting(false);
    }
  }

  function toggleBranch(scope: BranchScope) {
    setBranchFocus(prev => ({ ...prev, [scope]: !prev[scope] }));
    if (!simRunning) {
      setSimStatus({ kind: "changed" });
    }
  }

  function simulate() {
    if (!graph || simRunning) return;
    const present = new Set(graph.nodes.map((n) => n.id));
    const ordered = SIM_ORDER.filter((id) => present.has(id)).filter((id) => {
      const scope = scopeOfNode(graph.nodes.find((n) => n.id === id) as PipelineNode);
      return !(BRANCH_SCOPES as readonly string[]).includes(scope) || branchFocus[scope as BranchScope];
    });
    const extras = graph.nodes.map((n) => n.id).filter((id) => !SIM_ORDER.includes(id));
    const path = [...ordered, ...extras];
    if (!path.length) return;
    setSimRunning(true);
    setSimDone([]);
    setSimNode("");
    let index = 0;
    const tick = () => {
      if (index >= path.length) {
        setSimNode("");
        setSimRunning(false);
        setSimStatus({ kind: "done" });
        return;
      }
      const id = path[index];
      setSimNode(id);
      setSimStatus({ kind: "running", index: index + 1, total: path.length, nodeId: id });
      if (index > 0) {
        setSimDone((prev) => [...prev, path[index - 1]]);
      }
      index += 1;
      simTimer.current = setTimeout(tick, 520);
    };
    tick();
  }

  const processDirty = !!processSettings && !!savedProcessSettings && JSON.stringify(processSettings) !== savedProcessSettings;
  const bodyChanged = !!detail && draft !== detail.effective_prompt;
  const today = new Date().toISOString().slice(0, 10);
  const activeName = detail?.versions?.find(v => v.version === detail.active_version)?.name;
  const defaultName = bodyChanged || !activeName ? today : activeName;
  const resolvedName = versionName?.trim() || defaultName;
  const renaming = !!detail?.active_version && !bodyChanged && resolvedName !== activeName;
  const nextVersion = (detail?.versions?.reduce((n, v) => Math.max(n, v.version), 0) ?? 0) + 1;
  const promptDirty = !!detail && (
    bodyChanged || renaming
    || (!centralizedSettings && (runtimeDraft.base_url !== (detail.base_url || "")
      || runtimeDraft.model !== (detail.model || "")
      || runtimeDraft.api_key !== ""
      || runtimeDraft.clear_api_key
      || runtimeDraft.temperature !== Number(detail.temperature ?? 0.3)
      || runtimeDraft.max_tokens !== Number(detail.max_tokens || detail.default_max_tokens || DEFAULT_MODEL_OUTPUT_TOKENS)))
  );
  const dirty = processDirty || promptDirty;
  const detailScope = scopeOfStage(detail?.id || "");
  const detailScopeMeta = SCOPE_META[detailScope];
  const detailScopeText = scopeTexts(detailScope, lang, detailScopeMeta);

  const promptGroups = useMemo(() => {
    const buckets = new Map<ScopeKey, PromptSummary[]>();
    for (const prompt of prompts) {
      const scope = scopeOfStage(prompt.id);
      const list = buckets.get(scope) || [];
      list.push(prompt);
      buckets.set(scope, list);
    }
    return PROMPT_GROUP_ORDER
      .map((scope) => ({ scope, label: groupLabel(scope, lang, PROMPT_GROUP_LABEL[scope]), items: buckets.get(scope) || [] }))
      .filter((group) => group.items.length > 0);
  }, [prompts, lang]);

  const enabledBranches = BRANCH_SCOPES.filter((scope) => branchFocus[scope]).length;

  const simStatusText = simStatus.kind === "idle"
    ? studioT(lang, "待运行 · 点击「模拟运行」看闭环")
    : simStatus.kind === "changed"
      ? studioT(lang, "分支视图已调整 · 点击「模拟运行」按新路径演示")
      : simStatus.kind === "done"
        ? studioT(lang, "闭环完成 · 已发布并等待下一批会话回流")
        : (() => {
            const n = graph?.nodes.find(x => x.id === simStatus.nodeId);
            const label = n ? nodeLabel(n, lang) : (simStatus.nodeId || "");
            return lang === "en"
              ? `Running ${simStatus.index}/${simStatus.total} · ${label}`
              : `执行中 ${simStatus.index}/${simStatus.total} · ${label}`;
          })();

  return (
    <div className="workspace-page">
      <div className="ps-stack">
        <section className="ps-glass ps-pipeline" aria-label={studioT(lang, "Skills 自进化链路")}>
          <div className="ps-panel-head">
            <div>
              <h2>{studioT(lang, "Skills 自进化链路")}</h2>
              <div className="ps-panel-sub">
                {studioT(lang, "从会话入库到发布回流的完整闭环：每个色框代表一个作用域，可单独聚焦；点击任意 LLM 节点直接编辑该阶段的 Prompt 与参数。")}
              </div>
            </div>
            <div className="ps-panel-tools">
              <span className="ps-sim-status">{simStatusText}</span>
              <span className="ps-lang-toggle" role="group" aria-label="Language">
                <button type="button" className={lang === "zh" ? "on" : ""} onClick={() => changeLang("zh")}>中文</button>
                <button type="button" className={lang === "en" ? "on" : ""} onClick={() => changeLang("en")}>EN</button>
              </span>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => { refresh(); if (selectedId) loadDetail(selectedId); setPreviewRevision(v => v + 1); }}
                disabled={loading || saving}
              >
                {studioT(lang, "刷新")}
              </Button>
              <Button size="sm" onClick={simulate} disabled={!graph?.nodes?.length || simRunning}>
                {simRunning ? studioT(lang, "运行中…") : studioT(lang, "模拟运行")}
              </Button>
            </div>
          </div>

          <div className="ps-legend">
            <span className="ps-legend-title">{studioT(lang, "作用域")}</span>
            {(Object.keys(SCOPE_META) as ScopeKey[]).filter((key) => key !== "other").map((key) => (
              <span key={key} className="ps-lg">
                <span className="ps-swatch" style={{ background: SCOPE_META[key].color }} />
                {scopeTexts(key, lang, SCOPE_META[key]).short}
              </span>
            ))}
            <span style={{ width: 1, height: 16, background: "rgba(95,124,163,.2)" }} />
            <span className="ps-legend-title">{studioT(lang, "节点类型")}</span>
            {(["llm", "logic", "gate", "io"] as const).map((kind) => (
              <span key={kind} className={`ps-kind ${kind}`}>{kindLabel(kind, lang, KIND_LABEL[kind])}</span>
            ))}
            <span className="ps-chip accent" style={{ marginLeft: "auto" }}>
              {lang === "en"
                ? `${enabledBranches}/3 branches enabled · affects focus & simulation path only`
                : `已启用分支 ${enabledBranches}/3 · 仅影响链路聚焦与模拟路径`}
            </span>
          </div>

          {isAdmin && !centralizedSettings && (
            <div style={{ padding: "10px 16px 0" }}>
              <EvolutionBatch active={active} revision={previewRevision} />
            </div>
          )}

          <EvolutionPipeline
            graph={graph}
            selectedPrompt={selectedId}
            onPick={selectPrompt}
            loading={loading}
            error={graphError}
            processSettings={processSettings}
            branchFocus={branchFocus}
            onToggleBranch={toggleBranch}
            simNode={simNode}
            simDone={simDone}
            lang={lang}
          />

          <div className="ps-loopback">
            <svg viewBox="0 0 120 28" fill="none" stroke="#5a77a6" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M114 8H26C14 8 8 14 8 20c0 5 4 6 10 6h84" strokeDasharray="4 4" opacity=".65" />
              <path d="M108 4l8 4-8 4" />
            </svg>
            <div>
              <div className="ps-loop-title">{studioT(lang, "发布回流 · 闭环")}</div>
              <div className="ps-loop-sub">{studioT(lang, "发布后的 Skill 新版本成为下一轮基线；后续会话继续入库、分析，进入下一轮进化。")}</div>
            </div>
            <div className="ps-loop-right">
              <span className="ps-chip good"><span className="ps-dot" />{studioT(lang, "发布即更新线上版本")}</span>
              <span className="ps-chip">{studioT(lang, "回放记录可追溯")}</span>
            </div>
          </div>
        </section>

        <div className="ps-workspace">
          {/* ---- Prompt list ---- */}
          <aside className="ps-glass ps-list" aria-label={studioT(lang, "可编辑 Prompt")}>
            <div className="ps-list-head">
              <b>{studioT(lang, "可编辑 Prompt")}</b>
              <span className="ps-chip accent">{lang === "en" ? `${prompts.length}` : `${prompts.length} 个`}</span>
            </div>
            <div className="ps-list-body">
              {promptGroups.map((group) => (
                <div key={group.scope}>
                  <div className="ps-group">{group.label}</div>
                  {group.items.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => selectPrompt(p.id)}
                      className={cn("ps-item", selectedId === p.id && "active")}
                    >
                      <span className="ps-item-dot" style={{ background: SCOPE_META[group.scope].color }} />
                      <span className="name">{nodeLabel({ id: p.id, label: p.label }, lang)}</span>
                      {(p.overridden || p.settings_overridden) && <span className="tag">{studioT(lang, "已改")}</span>}
                    </button>
                  ))}
                </div>
              ))}
              {!prompts.length && <Empty>{studioT(lang, "暂无 prompt。")}</Empty>}
            </div>
            <div className="ps-list-foot">
              <div className="font-bold text-muted-foreground">{studioT(lang, "测试数据源")}</div>
              <select
                aria-label={studioT(lang, "测试数据源")}
                value={testSession}
                onChange={(event) => setTestSession(event.target.value)}
              >
                <option value="">{studioT(lang, "选择真实 Session")}</option>
                {sessions.map((session) => (
                  <option key={session.session_id} value={session.session_id}>
                    {(session.title || session.session_id).slice(0, 32)}
                  </option>
                ))}
              </select>
              {testSession && (
                <div style={{ marginTop: 6 }}>{studioT(lang, "当前阶段测试会使用该 Session 构造真实 User Message。")}</div>
              )}
            </div>
          </aside>

          {/* ---- Editor + test ---- */}
          <div className="ps-stack">
            {!detail ? (
              <section className="ps-glass">
                <div className="ps-list-head"><b>{studioT(lang, "Prompt 编辑器")}</b></div>
                <div className="ps-empty">{studioT(lang, "选择左侧一个 prompt 开始查看与编辑。")}</div>
              </section>
            ) : (
              <>
                <section className="ps-glass ps-editor">
                  <div className="ps-editor-head">
                    <div>
                      <div className="ps-title-row">
                        <h2>{nodeLabel({ id: detail.id, label: detail.label }, lang)}</h2>
                        {detail.overridden || detail.settings_overridden
                          ? <span className="ps-chip warn">{studioT(lang, "自定义")}</span>
                          : <span className="ps-chip gray">{studioT(lang, "默认")}</span>}
                        {dirty && <span className="ps-chip blue">{studioT(lang, "未保存")}</span>}
                        <span className="ps-scope-chip" style={{ "--c": detailScopeMeta.color } as CSSProperties}>
                          <span className="ps-scope-dot" />
                          {detailScopeText.name}
                        </span>
                      </div>
                      <div className="ps-editor-desc">{nodeDescription({ id: detail.id, label: detail.label, description: detail.description }, lang)}</div>
                    </div>
                    <div className="ps-editor-actions">
                      <Button variant="ghost" size="sm" onClick={() => setTab((v) => (v === "diff" ? "text" : "diff"))}>
                        {tab === "diff" ? studioT(lang, "返回编辑") : studioT(lang, "对照默认")}
                      </Button>
                      {!centralizedSettings && detail.settings_overridden && (
                        <Button variant="outline" size="sm" onClick={() => switchVersion(true)} disabled={!isAdmin || saving || dirty || inlineName !== null}>
                          {studioT(lang, "恢复该阶段默认文本和模型设置")}
                        </Button>
                      )}
                      <div className="grid gap-1">
                        <div className="flex flex-wrap items-center gap-2">
                          {isAdmin && (
                            <label className="flex items-center gap-2 text-xs">{studioT(lang, "版本名称")}
                              <input
                                aria-label={studioT(lang, "版本名称")}
                                maxLength={100}
                                value={versionName ?? defaultName}
                                placeholder={defaultName}
                                disabled={saving}
                                onChange={e => setVersionName(e.target.value)}
                                className="h-8 w-36 rounded-md border bg-background px-2 text-sm"
                              />
                            </label>
                          )}
                          <Button size="sm" onClick={save} disabled={!isAdmin || saving || !dirty || inlineName !== null}>
                            {saving ? studioT(lang, "保存中…") : studioT(lang, detail.id === BLACKLIST_STAGE ? "保存并选用版本" : "保存并生效")}
                          </Button>
                        </div>
                        {isAdmin && (
                          <span className="text-xs text-muted-foreground">
                            {bodyChanged
                              ? (lang === "en" ? `Creates v${nextVersion} · ${resolvedName}` : `将创建 v${nextVersion} · ${resolvedName}`)
                              : renaming
                                ? (lang === "en" ? `Renames v${detail.active_version} only; no new version` : `仅重命名 v${detail.active_version}，不创建新版`)
                                : (lang === "en" ? `Editing text creates v${nextVersion}; default name: ${today}` : `修改正文将创建 v${nextVersion}，默认名称：${today}`)}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>

                  <div className="ps-versionbar">
                    <div className="ps-version-row">
                      <span>{studioT(lang, detail.id === BLACKLIST_STAGE ? "当前选用版本：" : "当前生效版本：")}</span>
                      {detail.active_version ? <>
                        <strong>v{detail.active_version} ·</strong>
                        {!isAdmin ? <strong>{activeName}</strong> : inlineName === null ?
                          <button type="button" title={studioT(lang, "修改当前版本名称")} disabled={saving}
                            className="ps-linkbtn"
                            onClick={() => setInlineName(activeName ?? "")}>{activeName}</button> :
                          <form className="flex flex-wrap items-center gap-2"
                            onSubmit={e => { e.preventDefault(); void renameActive(); }}>
                            <input aria-label={studioT(lang, "当前生效版本名称")} autoFocus maxLength={100} disabled={saving}
                              className="h-8 w-40 rounded-md border bg-background px-2"
                              value={inlineName} onFocus={e => e.target.select()} onChange={e => setInlineName(e.target.value)}
                              onKeyDown={e => { if (e.key === "Escape" && !e.nativeEvent.isComposing) setInlineName(null); }} />
                            <Button type="submit" size="sm" disabled={saving || !inlineName.trim() || inlineName.trim() === activeName}>{studioT(lang, "保存名称")}</Button>
                            <Button type="button" size="sm" variant="ghost" disabled={saving} onClick={() => setInlineName(null)}>{studioT(lang, "取消")}</Button>
                          </form>}
                      </> : <strong>{studioT(lang, "内置默认")}</strong>}
                    </div>
                    <div className="ps-version-row">
                      <label className="flex items-center gap-1.5">{studioT(lang, "查看版本")}
                        <select aria-label={studioT(lang, "查看版本")} value={previewVersion}
                          onChange={e => setPreviewVersion(Number(e.target.value))}>
                          <option value={0}>{studioT(lang, "内置默认（随系统升级更新）")}</option>
                          {detail.versions?.map(v => <option key={v.version} value={v.version}>v{v.version} · {v.name}</option>)}
                        </select>
                      </label>
                      <Button size="sm" variant="outline" disabled={!isAdmin || saving || dirty || inlineName !== null || previewVersion === detail.active_version}
                        onClick={() => switchVersion()}>{studioT(lang, previewVersion ? "使用此版本" : "使用内置默认")}</Button>
                      {previewVersion !== detail.active_version && (
                        <span className="ps-preview-note">{studioT(lang, "仅预览。切换只影响新任务；编辑区仍是当前生效版本。")}</span>
                      )}
                    </div>
                    {previewVersion !== detail.active_version && (
                      <pre className="ps-preview-pre">{previewVersion
                        ? detail.versions.find(v => v.version === previewVersion)?.body : detail.default_prompt}</pre>
                    )}
                  </div>

                  <div className="ps-tabs" role="tablist">
                    {([
                      ["text", "提示词正文"],
                      ["model", "模型与采样"],
                      ["process", "过程参数"],
                      ["diff", "对照默认"],
                    ] as const).map(([key, label]) => (
                      <button key={key} type="button" role="tab" aria-selected={tab === key}
                        className="ps-tab" onClick={() => setTab(key)}>
                        {studioT(lang, label)}
                      </button>
                    ))}
                  </div>

                  <div className="ps-tab-body">
                    {tab === "text" && (
                      <div className="ps-editor-block">
                        {detail.id === BLACKLIST_STAGE && (
                          <EvolutionBlacklistControls
                            settings={processSettings}
                            revision={detail.revision}
                            canManage={isAdmin}
                            disabled={saving || dirty}
                            onSettings={value => {
                              setProcessSettings(value);
                              setSavedProcessSettings(JSON.stringify(value));
                              setDetail(current => current?.id === BLACKLIST_STAGE && value.revision !== undefined
                                ? { ...current, revision: value.revision } : current);
                            }}
                            onDraft={setDraft}
                          />
                        )}
                        {!isAdmin && (
                          <div className="ps-note">{studioT(lang, "当前账号不是管理员，只能查看 prompt，无法保存或测试。")}</div>
                        )}
                        {detail.entity_reference_addendum && (
                          <section aria-label={studioT(lang, "实体引用规则")} className="ps-entity">
                            <h3>{studioT(lang, "实体引用规则（运行时自动附加）")}</h3>
                            <pre>{detail.entity_reference_addendum}</pre>
                          </section>
                        )}
                        <div>
                          <div className="ps-field-label">
                            <span>{studioT(lang, detail.id === BLACKLIST_STAGE ? "共享提示词（可编辑）" : "当前 System Prompt（可编辑）")}</span>
                            <span className="hint">{studioT(lang, "支持 Markdown 结构；变量用")} <span className="mono">{"{}"}</span> {studioT(lang, "占位")}</span>
                          </div>
                          <textarea
                            aria-label="System Prompt"
                            value={draft}
                            disabled={!isAdmin}
                            maxLength={detail.id === BLACKLIST_STAGE ? 6000 : undefined}
                            onChange={(e) => setDraft(e.target.value)}
                            spellCheck={false}
                            className="ps-textarea"
                          />
                          <div className="ps-var-row">
                            <span className="ps-var-label">{lang === "en" ? `${draft.length} chars` : `${draft.length} 字符`}</span>
                            {!!detail.variables?.length && <span className="ps-var-label">{studioT(lang, "· 输入变量")}</span>}
                            {detail.variables?.map((v) => (
                              <span key={v} className="ps-var">{v}</span>
                            ))}
                          </div>
                        </div>
                        {!detail.text_only && (
                          <div className="ps-inline-pills">
                            <Pill tone="gray">temperature {detail.temperature}</Pill>
                            <Pill tone="gray">max tokens {detail.max_tokens}</Pill>
                            <Pill tone={detail.model ? "blue" : "gray"}>
                              {detail.model || studioT(lang, "继承租户默认模型")}
                            </Pill>
                            <Pill tone={detail.api_key_present ? "green" : "gray"}>
                              {detail.api_key_present ? studioT(lang, "独立 Key") : studioT(lang, "继承租户 Key")}
                            </Pill>
                            <Pill tone="gray">
                              {detail.module}.{detail.symbol}
                            </Pill>
                            {detail.injects_shared_blocks && <Pill tone="purple">{studioT(lang, "支持共享块 __…__")}</Pill>}
                          </div>
                        )}
                        {["evolve_skill", "create_skill", "experience_auto", "experience_manual"].includes(detail.id) && detail.expanded_prompt && (
                          <details className="ps-details">
                            <summary>{studioT(lang, "查看拼装后的提示词")}</summary>
                            <pre className="mono">{detail.expanded_prompt}</pre>
                          </details>
                        )}
                      </div>
                    )}

                    {tab === "model" && (
                      <div className="ps-editor-block">
                        {centralizedSettings || detail.text_only ? (
                          <div className="ps-note">
                            {studioT(lang, "该阶段使用集中配置：模型与采样参数由租户统一管理，此处仅可查看与编辑 Prompt 正文。")}
                          </div>
                        ) : (
                          <>
                            <div className="ps-grid2">
                              <label className="ps-field md:col-span-2">
                                <span>{studioT(lang, "阶段模型")}</span>
                                <input
                                  value={runtimeDraft.model}
                                  disabled={!isAdmin}
                                  placeholder={studioT(lang, "留空继承全局模型")}
                                  onChange={(event) => setRuntimeDraft({ ...runtimeDraft, model: event.target.value })}
                                />
                              </label>
                              <label className="ps-field md:col-span-2">
                                <span>Base URL</span>
                                <input
                                  value={runtimeDraft.base_url}
                                  disabled={!isAdmin}
                                  placeholder={studioT(lang, "留空继承租户默认 Base URL")}
                                  onChange={(event) => setRuntimeDraft({ ...runtimeDraft, base_url: event.target.value })}
                                />
                              </label>
                              <div className="ps-field md:col-span-2">
                                <span>API Key{detail.api_key_present ? studioT(lang, "（已配置，留空保留）") : ""}</span>
                                <input
                                  type="password"
                                  value={runtimeDraft.api_key}
                                  disabled={!isAdmin || runtimeDraft.clear_api_key}
                                  placeholder={detail.api_key_present ? studioT(lang, "输入新值替换阶段 Key") : studioT(lang, "留空继承租户默认 Key")}
                                  onChange={(event) => setRuntimeDraft({ ...runtimeDraft, api_key: event.target.value })}
                                />
                                {isAdmin && detail.api_key_present && (
                                  <label className="mt-1 flex items-center gap-2 text-[11px] text-muted-foreground">
                                    <input
                                      type="checkbox"
                                      checked={runtimeDraft.clear_api_key}
                                      onChange={(event) => setRuntimeDraft({
                                        ...runtimeDraft,
                                        api_key: "",
                                        clear_api_key: event.target.checked,
                                      })}
                                    />
                                    {studioT(lang, "清除阶段 Key，改为继承租户默认 Key")}
                                  </label>
                                )}
                              </div>
                              <label className="ps-field">
                                <span>Temperature</span>
                                <input
                                  type="number"
                                  min="0"
                                  max="2"
                                  step="0.1"
                                  value={runtimeDraft.temperature}
                                  disabled={!isAdmin}
                                  onChange={(event) => setRuntimeDraft({ ...runtimeDraft, temperature: Number(event.target.value) })}
                                />
                              </label>
                              <label className="ps-field">
                                <span>{studioT(lang, "最大输出 Token")}</span>
                                <input
                                  type="number"
                                  min="1"
                                  value={runtimeDraft.max_tokens}
                                  disabled={!isAdmin}
                                  onChange={(event) => setRuntimeDraft({ ...runtimeDraft, max_tokens: Number(event.target.value) })}
                                />
                              </label>
                            </div>
                            <div className="ps-note">
                              {lang === "en"
                                ? `Current sampling defaults: ${detail.default_temperature} temperature · ${detail.default_max_tokens} max tokens. Empty connection fields inherit the tenant's default model per field.`
                                : `当前采样默认：${detail.default_temperature} temperature · ${detail.default_max_tokens} max tokens。连接配置留空时逐项继承当前租户的默认模型。`}
                            </div>
                          </>
                        )}
                      </div>
                    )}

                    {tab === "process" && (
                      <div className="ps-editor-block">
                        {processSettings && (!centralizedSettings || detail.id === "create_skill") ? (
                          <>
                            <StageProcessSettings
                              stageId={detail.id}
                              settings={processSettings}
                              disabled={!isAdmin}
                              onChange={setProcessSettings}
                              lang={lang}
                            />
                            <div className="ps-note">
                              {studioT(lang, "这些参数与当前 Prompt 属于同一阶段，点击「保存并生效」时一起持久化。链路图上的分支开关只控制视图聚焦与模拟路径；实际执行由触发方式与过程参数决定。")}
                            </div>
                          </>
                        ) : (
                          <div className="ps-note">{studioT(lang, "当前配置模式下没有可编辑的过程参数。")}</div>
                        )}
                      </div>
                    )}

                    {tab === "diff" && (
                      <div className="ps-editor-block">
                        <div className="ps-diff-grid">
                          <div className="ps-diff-col">
                            <h4>{studioT(lang, "默认 Prompt")}</h4>
                            <pre>{detail.default_prompt}</pre>
                          </div>
                          <div className="ps-diff-col added">
                            <h4>{studioT(lang, "当前 Prompt（编辑区）")}</h4>
                            <pre>{draft}</pre>
                          </div>
                        </div>
                        <div className="ps-var-row">
                          <span className="ps-var-label">{lang === "en"
                            ? `Default ${detail.default_prompt.length} chars · Current ${draft.length} chars`
                            : `默认 ${detail.default_prompt.length} 字符 · 当前 ${draft.length} 字符`}</span>
                          <button
                            type="button"
                            className="ps-linkbtn"
                            onClick={() => setDraft(detail.default_prompt)}
                            disabled={!isAdmin}
                          >
                            {studioT(lang, "用默认覆盖编辑区")}
                          </button>
                        </div>
                      </div>
                    )}
                  </div>

                  <div className="ps-editor-foot">
                    <div>
                      {lang === "en" ? `${draft.length} chars · Stage ID: ` : `${draft.length} 字符 · 阶段 ID：`}<span className="mono">{detail.id}</span>{lang === "en" ? " · Current scope: " : " · 当前作用域："}<b>{detailScopeText.name}</b>
                    </div>
                    <div className="ps-foot-right">
                      {detail.module && <span className="mono">{detail.module}.{detail.symbol}</span>}
                      <span className="ps-chip">{lang === "en" ? `Version v${detail.active_version || "default"} · ${activeName || "built-in"}` : `版本 v${detail.active_version || "默认"} · ${activeName || "内置"}`}</span>
                    </div>
                  </div>
                </section>

                {/* ---- Test panel ---- */}
                {!detail.text_only && (
                  <Panel title={studioT(lang, "测试运行（真实输入/输出，非黑盒）")}>
                    <div className="space-y-3 p-4">
                      <div className="flex flex-wrap items-center gap-2">
                        <Pill tone={testSession ? "blue" : "gray"}>
                          {testSession ? studioT(lang, "已从左侧选择测试数据") : studioT(lang, "请在左侧选择测试数据")}
                        </Pill>
                        <Button size="sm" onClick={runTest} disabled={!isAdmin || testing || !testSession}>
                          {testing ? studioT(lang, "运行中…") : studioT(lang, "用当前编辑内容测试")}
                        </Button>
                        <span className="ml-auto text-[11px] text-muted-foreground">
                          {studioT(lang, "使用编辑区的 prompt（不必先保存）+ 所选会话，调用进化模型返回真实结果。")}
                        </span>
                      </div>

                      {testResult ? (
                        <div className="grid gap-3">
                          <div className="grid gap-3 lg:grid-cols-3">
                            <IoBlock title={studioT(lang, "① System Prompt（实际下发）")} body={testResult.system_prompt} lang={lang} />
                            <IoBlock title={studioT(lang, "② User 消息（由会话构造）")} body={testResult.user_message} lang={lang} />
                            <IoBlock title={studioT(lang, "③ 模型输出")} body={testResult.output} highlight lang={lang} />
                          </div>
                          {testResult.rounds && testResult.rounds.length > 0 ? (
                            <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                              <span>{studioT(lang, "循环轮次：")}</span>
                              {testResult.rounds.map((r) => (
                                <span
                                  key={r.round}
                                  className="rounded bg-muted px-1.5 py-0.5 font-mono"
                                  title={r.error || (r.errors || []).join("；") || ""}
                                >
                                  R{r.round}·{r.action || (r.tools && r.tools.length ? r.tools.join("+") : r.type)}
                                </span>
                              ))}
                            </div>
                          ) : null}
                        </div>
                      ) : (
                        <Empty>{studioT(lang, "选择会话后点击「测试」，即可看到该阶段实际的 system prompt、user 输入和模型输出。")}</Empty>
                      )}
                    </div>
                  </Panel>
                )}
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function EvolutionPipeline({
  graph,
  selectedPrompt,
  onPick,
  loading,
  error,
  processSettings,
  branchFocus,
  onToggleBranch,
  simNode,
  simDone,
  lang,
}: {
  graph: PipelineGraph | null;
  selectedPrompt: string;
  onPick: (stageId: string) => void;
  loading: boolean;
  error: string;
  processSettings: EvolveProcessSettings | null;
  branchFocus: Record<BranchScope, boolean>;
  onToggleBranch: (scope: BranchScope) => void;
  simNode: string;
  simDone: string[];
  lang: StudioLang;
}) {
  if (loading && !graph) {
    return <div className="ps-empty">{studioT(lang, "链路加载中…")}</div>;
  }
  if (error && !graph) {
    return <div className="ps-empty">{lang === "en" ? `Failed to load pipeline: ${error}` : `链路加载失败：${error}`}</div>;
  }
  if (!graph?.nodes?.length) {
    return <div className="ps-empty">{studioT(lang, "暂无链路节点。")}</div>;
  }

  const nodesByScope = new Map<ScopeKey, PipelineNode[]>();
  for (const node of graph.nodes) {
    const scope = scopeOfNode(node);
    const nodes = nodesByScope.get(scope) ?? [];
    nodes.push(node);
    nodesByScope.set(scope, nodes);
  }
  const hasParallel = graph.nodes.some((node) => node.parallel_group);
  const hasEntry = nodesByScope.has("intake") || nodesByScope.has("group");
  const hasSupporting = nodesByScope.has("experience") || nodesByScope.has("dataset") || nodesByScope.has("other");
  const hasBranches = nodesByScope.has("skill") || hasSupporting;

  const renderScope = (scope: ScopeKey) => {
    const nodes = nodesByScope.get(scope);
    return nodes && (
      <ScopeBox scope={scope} nodes={nodes} selectedPrompt={selectedPrompt} onPick={onPick}
        processSettings={processSettings} branchFocus={branchFocus} onToggleBranch={onToggleBranch}
        simNode={simNode} simDone={simDone} lang={lang} />
    );
  };
  return (
    <div className="ps-flow">
      {hasEntry && (
        <div className="ps-col">
          {renderScope("intake")}
          {nodesByScope.has("intake") && nodesByScope.has("group") && (
            <FlowConnector label={studioT(lang, "分析完成")} vertical />
          )}
          {renderScope("group")}
        </div>
      )}
      {hasEntry && hasBranches && <FlowConnector label={studioT(lang, "按条件分流")} />}
      {hasBranches && (
        <div
          className={cn("ps-branch-columns", hasSupporting && nodesByScope.has("skill") && "is-split")}
          role={hasParallel ? "group" : undefined}
          aria-label={hasParallel ? studioT(lang, "技能进化与测试集并行") : undefined}
        >
          {renderScope("skill")}
          {hasSupporting && (
            <div className="ps-col">
              {renderScope("experience")}
              {renderScope("dataset")}
              {renderScope("other")}
            </div>
          )}
        </div>
      )}
      {nodesByScope.has("publish") && (
        <>
          {(hasEntry || hasBranches) && <FlowConnector label={studioT(lang, "验证或发布")} />}
          <div className="ps-col">{renderScope("publish")}</div>
        </>
      )}
    </div>
  );
}

function FlowConnector({ label, vertical }: { label: string; vertical?: boolean }) {
  return (
    <div className={cn("ps-connector", vertical && "vertical")}>
      <svg viewBox="0 0 44 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M4 9h35M32 3.5 39 9 32 14.5" />
      </svg>
      <span>{label}</span>
    </div>
  );
}

function ScopeBox({
  scope,
  nodes,
  selectedPrompt,
  onPick,
  processSettings,
  branchFocus,
  onToggleBranch,
  simNode,
  simDone,
  lang,
}: {
  scope: ScopeKey;
  nodes: PipelineNode[];
  selectedPrompt: string;
  onPick: (stageId: string) => void;
  processSettings: EvolveProcessSettings | null;
  branchFocus: Record<BranchScope, boolean>;
  onToggleBranch: (scope: BranchScope) => void;
  simNode: string;
  simDone: string[];
  lang: StudioLang;
}) {
  const meta = SCOPE_META[scope];
  const texts = scopeTexts(scope, lang, meta);
  const isBranch = !!meta.branch;
  const branchScope = isBranch ? (scope as BranchScope) : null;
  const enabled = branchScope ? branchFocus[branchScope] : true;
  const status = scopeStatus(scope, processSettings, lang);

  return (
    <div className={cn("ps-scope", !enabled && "off")} style={{ "--c": meta.color } as CSSProperties} data-scope={scope}>
      <div className={cn("ps-scope-head", isBranch && "is-branch")}>
        <div className="ps-scope-name"><span className="ps-scope-dot" />{texts.name}</div>
        <div className="ps-scope-text">{texts.text}</div>
        <div className="ps-scope-actions">
          {status && <span className="ps-scope-tag">{status}</span>}
          <span className="ps-scope-tag">{texts.tag}</span>
        </div>
        {branchScope && (
          <button
            type="button"
            role="switch"
            aria-checked={enabled}
            aria-label={lang === "en" ? `Enable ${texts.name}` : `启用${meta.name}`}
            className="ps-switch"
            onClick={() => onToggleBranch(branchScope)}
          />
        )}
      </div>
      <div className="ps-nodes">
        {nodes.map((node) => {
          const isLlm = node.kind === "llm";
          const clickable = isLlm && !!node.prompt_id;
          const selected = clickable && node.prompt_id === selectedPrompt;
          const conditional = node.conditional === true;
          const glossaryEntry = lang === "zh" ? GLOSSARY[NODE_TERMS[node.id]] : undefined;
          const label = nodeLabel(node, lang);
          const desc = nodeDescription(node, lang);
          const running = simNode === node.id;
          const done = simDone.includes(node.id);
          return (
            <button
              key={node.id}
              type="button"
              disabled={!clickable || !enabled}
              onClick={() => clickable && node.prompt_id && onPick(node.prompt_id)}
              title={[
                conditional
                  ? (lang === "en" ? `${desc} (Conditional: runs only when prerequisites are met)` : `${node.description || node.label}（条件触发：仅在满足前置条件时执行）`)
                  : desc,
                glossaryEntry ? `${glossaryEntry.label}：${glossaryEntry.desc}` : "",
              ].filter(Boolean).join("\n")}
              className={cn("ps-node", clickable && "clickable", selected && "selected", running && "running", done && "done")}
            >
              <span className="ps-node-top">
                <span className={`ps-kind ${node.kind}`}>{kindLabel(node.kind, lang, KIND_LABEL[node.kind])}</span>
                <span className="ps-node-chips">
                  {conditional && <span className="ps-mini cond">{studioT(lang, "条件")}</span>}
                  {node.join === "all" && <span className="ps-mini join">{studioT(lang, "汇合")}</span>}
                  {node.overridden && <span className="ps-mini ov">{studioT(lang, "已改")}</span>}
                </span>
              </span>
              <span className="ps-node-title">{label}</span>
              <span className="ps-node-desc">{desc}</span>
              <span className="ps-node-foot">
                <span className="ps-node-prompt">
                  {clickable
                    ? `prompt_id: ${node.prompt_id}`
                    : node.kind === "logic" ? studioT(lang, "路由 · 不调模型")
                      : node.kind === "gate" ? studioT(lang, "门禁 · 等待/校验")
                        : node.kind === "llm" ? studioT(lang, "模型处理") : studioT(lang, "IO · 接入/写出")}
                </span>
                {clickable && <span className="ps-node-edit">{studioT(lang, "编辑 Prompt →")}</span>}
              </span>
            </button>
          );
        })}
      </div>
      {scope === "group" && (
        <div className="ps-branch-note">{lang === "en"
          ? <>Sessions without a Skill go to the <b>no-skill bucket</b> → Create Skill</>
          : <>无技能会话进入 <b>no-skill 桶</b> → 走「新建技能 Create」</>}</div>
      )}
      {scope === "experience" && (
        <div className="ps-branch-note">{lang === "en"
          ? "Passing the experience branch goes straight to publish without waiting for skill replay; batches into the same Skill candidate when combined with the skill branch"
          : "经验分支通过后直接进入发布，不必等技能回放；与技能分支写入同一 Skill 候选时合批发布"}</div>
      )}
      {scope === "skill" && (
        <div className="ps-branch-note">{lang === "en"
          ? "Merge runs only when two evolution versions of the same Skill conflict; otherwise goes straight to validation"
          : "同名技能的两个进化版本冲突时才触发 Merge；未冲突直接进入验证"}</div>
      )}
      {scope === "dataset" && (
        <div className="ps-branch-note">{lang === "en"
          ? "Starts in parallel with skill evolution, using the same Sessions and cross-cycle Evidence"
          : "与技能进化并行启动，使用同一批 Session 与跨周期 Evidence"}</div>
      )}
      {scope === "publish" && (
        <div className="ps-fail-branch">{lang === "en"
          ? <>Validation failed / insufficient evidence → <b>Manual review</b> (not written live; candidate and replay records kept)</>
          : <>校验未通过 / 证据不足 → <b>人工复核</b>（不写入线上，保留候选与回放记录）</>}</div>
      )}
    </div>
  );
}

function scopeStatus(scope: ScopeKey, settings: EvolveProcessSettings | null, lang: StudioLang): string {
  const evolve = (settings?.evolve || {}) as Record<string, unknown>;
  if (scope === "experience") {
    const mode = String(evolve.experience_trigger_mode ?? "inherit");
    return studioT(lang, mode === "automatic" ? "自动提炼" : mode === "manual" ? "手动提炼" : "沿用进化开关");
  }
  if (scope === "skill") {
    const mode = String(evolve.evolution_trigger_mode ?? "");
    return studioT(lang, mode === "automatic" ? "自动触发" : mode === "manual" ? "手动触发" : "按租户配置");
  }
  if (scope === "dataset") return studioT(lang, "随技能进化并行");
  return "";
}

function IoBlock({ title, body, highlight, lang }: { title: string; body: string; highlight?: boolean; lang: StudioLang }) {
  return (
    <div>
      <div className="mb-1.5 text-xs font-semibold text-muted-foreground">{title}</div>
      <pre
        className={cn(
          "mono h-[340px] overflow-auto whitespace-pre-wrap break-words rounded-lg border p-3 text-[11px] leading-relaxed",
          highlight ? "border-sidebar-primary bg-accent-soft" : "border-border bg-background"
        )}
      >
        {body || studioT(lang, "（空）")}
      </pre>
      <div className="mt-1 text-[11px] text-muted-soft">{lang === "en" ? `${(body || "").length} chars` : `${(body || "").length} 字符`}</div>
    </div>
  );
}

type StageParam = {
  group: "evolve" | "validation";
  key: string;
  label: string;
  kind: "boolean" | "number" | "select" | "text";
  options?: Array<{ value: string; label: string }>;
  min?: number;
  max?: number;
  /** Glossary key for terms that need an in-place explanation. */
  tip?: string;
};

const STAGE_PROCESS_PARAMS: Record<string, StageParam[]> = {
  evolve_skill: [
    { group: "evolve", key: "evolution_max_sessions", label: "每轮会话上限", kind: "number" },
    { group: "evolve", key: "min_group_sessions", label: "最少独立会话数", kind: "number", min: 1, max: 100 },
    { group: "evolve", key: "min_group_users", label: "最少不同用户数", kind: "number", min: 1, max: 100 },
    { group: "evolve", key: "evolution_trigger_mode", label: "进化触发方式", kind: "select", options: [
      { value: "manual", label: "仅手动触发" }, { value: "automatic", label: "定时自动触发" },
    ] },
    { group: "evolve", key: "evolution_interval_seconds", label: "自动触发间隔（秒）", kind: "number" },
    { group: "evolve", key: "experience_trigger_mode", label: "经验提炼触发方式", kind: "select", options: [
      { value: "inherit", label: "沿用进化的自动开关" },
      { value: "manual", label: "仅手动提炼" }, { value: "automatic", label: "独立定时提炼" },
    ] },
    { group: "evolve", key: "experience_interval_seconds", label: "自动经验提炼间隔（秒）", kind: "number" },
  ],
  create_skill: [
    { group: "evolve", key: "bundle_allow_delete", label: "允许删除 Bundle 文件", kind: "boolean" },
    { group: "evolve", key: "bundle_prompt_max_bytes", label: "Prompt 总预算", kind: "number" },
    { group: "evolve", key: "bundle_edit_max_bytes", label: "单文件编辑上限", kind: "number" },
  ],
  replay_checklist: [
    { group: "validation", key: "auto_evaluate", label: "自动提交验证", kind: "boolean" },
    { group: "validation", key: "publish_mode", label: "验证通过后", kind: "select", options: [
      { value: "manual", label: "必须人工审核发布" }, { value: "automatic", label: "自动发布" },
    ] },
  ],
};

// Pipeline node id -> glossary key, so the English stage names in node labels
// are explained where they are rendered.
const NODE_TERMS: Record<string, string> = {
  ingest: "ingest",
  analyze_session: "analyze",
  group: "group",
  evolve_skill: "evolve",
  create_skill: "create",
  merge: "merge",
  dataset_synthesis: "dataset",
  validate: "validate",
  replay_checklist: "checklist",
  publish: "publish",
};

function StageProcessSettings({
  stageId,
  settings,
  disabled,
  onChange,
  lang,
}: {
  stageId: string;
  settings: EvolveProcessSettings;
  disabled: boolean;
  onChange: (settings: EvolveProcessSettings) => void;
  lang: StudioLang;
}) {
  const params = STAGE_PROCESS_PARAMS[stageId] || [];
  function update(param: StageParam, value: boolean | number | string) {
    const group = (settings[param.group] || {}) as unknown as Record<string, unknown>;
    onChange({ ...settings, [param.group]: { ...group, [param.key]: value } });
  }
  return (
    <div className="rounded-lg border border-border bg-background/60 p-3">
      <div className="mb-1 text-xs font-bold">{studioT(lang, "该阶段过程参数")}</div>
      <div className="mb-3 text-[11px] text-muted-foreground">
        {studioT(lang, "这些参数与当前 Prompt 属于同一阶段，点击“保存并生效”时一起持久化。")}
      </div>
      {!params.length ? (
        <div className="text-xs text-muted-foreground">{studioT(lang, "该阶段没有独立过程参数，只使用上方模型采样参数。")}</div>
      ) : (
        <div className="ps-grid2">
          {params.map((param) => {
            const value = ((settings[param.group] || {}) as unknown as Record<string, unknown>)[param.key];
            if (param.kind === "boolean") {
              return <label key={`${param.group}.${param.key}`} className="ps-toggle-row"><Term term={param.tip || ""}>{studioT(lang, param.label)}</Term><input type="checkbox" disabled={disabled} checked={Boolean(value)} onChange={(event) => update(param, event.target.checked)} /></label>;
            }
            if (param.kind === "select") {
              return <label key={`${param.group}.${param.key}`} className="ps-field"><span><Term term={param.tip || ""}>{studioT(lang, param.label)}</Term></span><select disabled={disabled} value={String(value ?? "")} onChange={(event) => update(param, event.target.value)}>{param.options?.map((option) => <option key={option.value} value={option.value}>{studioT(lang, option.label)}</option>)}</select></label>;
            }
            if (param.kind === "text") {
              return <label key={`${param.group}.${param.key}`} className="ps-field"><span><Term term={param.tip || ""}>{studioT(lang, param.label)}</Term></span><input type="text" disabled={disabled} value={Array.isArray(value) ? value.join(", ") : String(value ?? "")} onChange={(event) => update(param, event.target.value)} /></label>;
            }
            return <label key={`${param.group}.${param.key}`} className="ps-field"><span><Term term={param.tip || ""}>{studioT(lang, param.label)}</Term></span><input type="number" min={param.min ?? 0} max={param.max} step={1} disabled={disabled} value={Number(value ?? 0)} onChange={(event) => update(param, Number(event.target.value))} /></label>;
          })}
        </div>
      )}
    </div>
  );
}
