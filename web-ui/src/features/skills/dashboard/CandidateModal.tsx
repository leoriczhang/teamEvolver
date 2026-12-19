import { api } from "@/api/client";
import { MergeSummary } from "../SkillConsolidation";
import { EntityReferences, SessionReference } from "@/components/EntityReferences";
import { Empty,InfoTip,ListViewport,PaginationControls,Pill,usePagedItems } from "@/components/common";
import { ArrowLeft } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
Dialog,
DialogContent,
DialogHeader,
DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import CandidateTargets from "@/features/ma/CandidateTargets";
import CandidateReplayHistory from "@/features/replay/CandidateReplayHistory";
import UnifiedDiffView,{ InlineDiffView } from "@/components/UnifiedDiffView";
import { readableExperienceLinks } from "../experiencePaths";
import PublicationRecord from "../PublicationRecord";
import type { EvalResult,ReplaySide,WorkbenchChecklistReport } from "@/features/replay/api/client";
import { recordedCandidateEvaluation, recordedStaticValidation, type Candidate, type CandidateFeedback } from "@/features/skills/api/client";
import ReplayBlockerNotice from "./ReplayBlockerNotice";
import { candidateBaseline } from "@/features/skills/provenance";
import CandidateFeedbackControls from "@/features/skills/dashboard/CandidateFeedback";
import CandidateExecutionSources from "./CandidateExecutionSources";
import CandidateChangeSelection from "./CandidateChangeSelection";
import CandidateReplayEvidence,{ EfficiencyTable } from "./CandidateReplayEvidence";
import { toastErr,toastOk } from "@/lib/toast";
import { useEffect,useRef,useState,type ReactNode } from "react";

type SkillDraft = {
  name: string;
  description: string;
  category: string;
  content: string;
};

function SecTitle({ children }: { children: ReactNode }) {
  return <div className="mt-5 mb-2.5 flex items-center gap-2 text-[13px] font-bold">{children}</div>;
}

function ReviewStep({ number, title, children }: { number: string; title: string; children: ReactNode }) {
  return <section id={`candidate-step-${number}`} className="candidate-step" aria-label={title}>
    <h2><span aria-hidden="true">{number}</span>{title}</h2>
    <div className="candidate-step-body">{children}</div>
  </section>;
}

function candidateName(cand: Candidate | null, ev: EvalResult | null, jobId: string | null): string {
  return cand?.skill_name || cand?.candidate_skill_name || cand?.candidate_skill?.name || ev?.skill_name || jobId || "-";
}

function skillToMd(skill?: Candidate["candidate_skill"] | Candidate["current_skill"]) {
  if (!skill) return "";
  const description = String(skill.description || "").replace(/"/g, '\\"');
  return `---\nname: ${skill.name || "unknown"}\ndescription: "${description}"\ncategory: ${skill.category || "general"}\n---\n\n${skill.content || ""}\n`;
}

function replayOutput(branch?: ReplaySide): string {
  if (!branch) return "";
  return (
    branch.response ||
    branch.final_response ||
    branch.response_text ||
    branch.rationale ||
    branch.error ||
    ""
  );
}

export default function CandidateModal({
  jobId,
  cand,
  ev,
  evaluating,
  detailLoading = false,
  detailError = "",
  onRetryDetail,
  open,
  readOnly = false,
  onClose,
  onEvaluate,
  onUpdated,
  onFeedbackSaved,
  showFeedback = true,
  onPublish,
  onReject,
  presentation = "dialog",
  backLabel = "返回候选",
}: {
  jobId: string | null;
  cand: Candidate | null;
  ev: EvalResult | null;
  evaluating: boolean;
  detailLoading?: boolean;
  detailError?: string;
  onRetryDetail?: () => void;
  open: boolean;
  readOnly?: boolean;
  onClose: () => void;
  onEvaluate: (force: boolean, method?: "auto" | "full_ab") => void;
  /** Called after the candidate skill content was edited and saved. */
  onUpdated?: (detail: Candidate) => void;
  onFeedbackSaved: (jobId: string, feedback: CandidateFeedback) => void;
  showFeedback?: boolean;
  onPublish?: (mode: "auto" | "confirm", revision?: number, reason?: string) => void | Promise<void>;
  onReject?: () => Promise<void>;
  presentation?: "dialog" | "page";
  backLabel?: string;
}) {
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [selectingChanges, setSelectingChanges] = useState(false);
  // Fresh detail payload returned by the edit endpoint; shadows the parent's
  // (now stale) props until the next evaluation refreshes them.
  const [override, setOverride] = useState<Candidate | null>(null);
  const [replayLoading, setReplayLoading] = useState(false);
  const [replayError, setReplayError] = useState("");
  const [historyExpanded, setHistoryExpanded] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [publishError, setPublishError] = useState("");
  const [confirmationReason, setConfirmationReason] = useState("");
  const publicationRequest = useRef(0);
  const replayRequest = useRef(0);
  const [draft, setDraft] = useState<SkillDraft>({ name: "", description: "", category: "general", content: "" });

  useEffect(() => {
    setEditing(false);
    setSelectingChanges(false);
    setOverride(null);
    setReplayLoading(false);
    setReplayError("");
    setPublishing(false);
    setPublishError("");
    setConfirmationReason("");
    publicationRequest.current += 1;
    replayRequest.current += 1;
  }, [jobId, open]);

  const activeCand = override && override.job_id === jobId
    && (!cand || (override.candidate_revision ?? 0) > (cand.candidate_revision ?? 0)
    || (override.candidate_revision === cand.candidate_revision
    && override.updated_at === cand.updated_at && override.review_status === cand.review_status)) ? override : cand;
  const activeEv = recordedCandidateEvaluation(activeCand === override && override ? override.evaluation : ev) ?? null;
  const changeGroups = activeCand?.change_groups ?? [];
  const changeSelections = activeCand?.change_selections ?? [];
  const selectedRevisionNeedsValidation = changeSelections.length > 0
    && (activeEv?.status !== "evaluated" || activeEv.candidate_revision !== activeCand?.candidate_revision);
  useEffect(() => setSelectingChanges(false), [activeCand?.candidate_revision, changeGroups.length]);
  const publicationPending = publishing || activeCand?.publication_pending === true;
  const evaluationRunning = evaluating || activeCand?.review_status === "validating" && !publicationPending;
  const blockers = cand && activeCand?.candidate_revision === cand.candidate_revision
    ? cand.replay_blockers ?? activeCand?.replay_blockers : activeCand?.replay_blockers;
  const replayBlocked = Boolean(blockers?.length);

  async function publish(mode: "auto" | "confirm") {
    if (!onPublish || publishing) return;
    const request = ++publicationRequest.current;
    setPublishing(true); setPublishError("");
    try {
      const reason = confirmationReason.trim();
      if (mode === "confirm" && reason) await onPublish(mode, activeCand?.candidate_revision, reason);
      else await onPublish(mode, activeCand?.candidate_revision);
    } catch (e) {
      if (request === publicationRequest.current) setPublishError(e instanceof Error ? e.message : "发布失败");
    } finally {
      if (request === publicationRequest.current) setPublishing(false);
    }
  }

  const rep = activeEv?.replay || {};
  const replayCases = rep.cases || [];
  const efficiencyDimensions = rep.efficiency?.dimensions || {};
  const decisionPolicy = rep.decision_policy || {};
  const lightweight = rep.validation_method === "candidate_execution";
  const historicalReplay = rep.baseline_mode === "original_session";
  const experienceOnly = rep.validation_method === "experience_only";
  const reviewed = rep.validation_method === "experience_review";
  const checklistPassed = lightweight ? rep.basic_validation?.status === "passed" && (rep.candidate_completed || 0) > 0
    : [rep.checklist?.baseline, rep.checklist?.candidate]
    .every(report => report?.all_satisfied === true && report.judge !== "unavailable" && (report.total || 0) > 0);
  const runtimePassed = rep.runtime_gate?.status === "passed";
  const canPublish = !reviewed && !evaluationRunning && !publicationPending && !activeCand?.latest_base_version
    && (experienceOnly || (rep.validation_method === "full_ab" && rep.ab_verdict === "accept"
        && (rep.ab_completed ?? 0) > 0 && checklistPassed && runtimePassed && !rep.error))
    && rep.verdict === "accept" && activeEv?.recommended_publish === true;
  const replayPager = usePagedItems(replayCases);
  const currentMd =
    activeEv?.current_skill_md ||
    activeCand?.current_skill_md ||
    skillToMd(activeCand?.current_skill || activeEv?.current_skill);
  const candidateMd =
    activeEv?.candidate_skill_md ||
    activeCand?.candidate_skill_md ||
    skillToMd(activeCand?.candidate_skill || activeEv?.candidate_skill) ||
    activeCand?.content_preview ||
    "";
  const bundleDiff = activeEv?.bundle_diff || activeCand?.bundle_diff;
  const changedFiles = (bundleDiff?.files || []).filter((file) => file.status !== "unchanged");
  const changeReasons = new Map((activeCand?.file_changes ?? activeCand?.candidate_skill?.file_changes)
    ?.map(({ path, reason }) => [path, reason]));
  const staticValidation = recordedStaticValidation(
    activeEv?.static_validation, activeCand?.static_validation, activeCand?.candidate_skill?.static_validation,
  );
  const action = activeEv?.proposed_action || activeCand?.proposed_action || "";
  const baselineLabel = candidateBaseline(activeCand);
  const missingCurrentText = baselineLabel === "新建技能 · 无基线版本"
    ? "（新建技能，无基线版本）"
    : "（未记录生成候选时的基线 SKILL.md）";
  const sourceSnapshots = new Set(activeCand?.execution_provenance?.map(source => source.session_id));
  const sourceIds = [...new Set(activeCand?.session_ids || [])].filter(id => !sourceSnapshots.has(id));

  function startEdit() {
    const skill = activeCand?.candidate_skill || activeEv?.candidate_skill;
    setDraft({
      name: String(skill?.name || ""),
      description: String(skill?.description || ""),
      category: String(skill?.category || "general"),
      content: String(skill?.content || ""),
    });
    setEditing(true);
  }

  async function saveEdit() {
    if (!jobId || saving) return;
    setSaving(true);
    try {
      const detail = await api<Candidate>(
        `/api/skill-candidates/${encodeURIComponent(jobId)}/content`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            candidate_revision: activeCand?.candidate_revision,
            name: draft.name,
            description: draft.description,
            category: draft.category,
            content: draft.content,
          }),
        }
      );
      setOverride(detail);
      setEditing(false);
      toastOk("已保存候选技能", "旧评估结果已失效，请重新评估后再发布");
      onUpdated?.(detail);
    } catch (e: any) {
      toastErr("保存失败", e.message);
    } finally {
      setSaving(false);
    }
  }

  function runEvaluate(force: boolean) {
    setOverride(null);
    onEvaluate(force);
  }

  async function loadReplay() {
    if (!jobId || replayLoading) return;
    const request = ++replayRequest.current;
    setReplayLoading(true);
    setReplayError("");
    try {
      const detail = await api<Candidate>(`/api/skill-candidates/${encodeURIComponent(jobId)}/detail`);
      if (request !== replayRequest.current) return;
      if (detail.candidate_revision !== activeCand?.candidate_revision) {
        throw new Error("候选版本已变更，请重新打开详情。");
      }
      setOverride(detail);
    } catch (error) {
      if (request === replayRequest.current) setReplayError(error instanceof Error ? error.message : "加载回放失败");
    } finally {
      if (request === replayRequest.current) setReplayLoading(false);
    }
  }

  let bodyInner: ReactNode;
  if (detailLoading || activeEv?.summary_only && !detailError) {
    bodyInner = <Empty>正在加载候选详情…</Empty>;
  } else if (detailError) {
    bodyInner = <div role="alert" className="rounded-lg border border-destructive/40 p-3 text-sm">
      加载候选详情失败：{detailError}
      {onRetryDetail && <Button variant="outline" size="sm" onClick={onRetryDetail}>重试</Button>}
    </div>;
  } else if (!activeCand && !activeEv) {
    bodyInner = <Empty>正在加载候选详情…</Empty>;
  } else {
    // Replay detail
    let replayHtml: ReactNode;
    if (publicationPending) {
      replayHtml = <div role="status" className="text-xs text-muted-foreground">
        正在发布候选，完成后自动更新发布结果。
      </div>;
    } else if (evaluationRunning) {
      const progress = activeCand?.replay_progress;
      replayHtml = <div role="status" className="text-xs text-muted-foreground">
        正在评估候选
        {progress && <>：已完成 {progress.completed} / {progress.total} 组用例</>}。
        {progress?.waiting_for_ma ? "回放在后台继续，每 10 分钟检查一次。" : "完成后自动更新评估结果。"}
      </div>;
    } else if (!activeEv) {
      replayHtml = readOnly ? <Empty>暂无可展示的验证结果。</Empty> : (
        <div className="flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
          <span>尚未验证。</span>
          <Button size="sm" disabled={editing || saving || replayBlocked || selectingChanges}
            onClick={() => runEvaluate(false)}>开始验证</Button>
        </div>
      );
    } else if (activeEv.status === "blocked") {
      replayHtml = <div className="text-xs text-destructive" role="status">评估受阻：{rep.reason || "回放输入不完整"}</div>;
    } else if (reviewed) {
      replayHtml = <div className="space-y-2 text-xs text-muted-foreground">
        <div>{rep.assessment?.reason || rep.reason}</div>
        <div>审阅引用：{rep.assessment?.evidence_refs.join("、") || "缺少适用 Evidence"}</div>
        <div>这条历史结果未执行回放，不能用于按验证结论发布。</div>
      </div>;
    } else {
      if (activeEv.replay_details_omitted) {
        replayHtml = <div className="text-xs text-muted-foreground">完整回放按需加载，包含双方的工具调用与回复。</div>;
      } else if (rep.datasets?.length) {
        replayHtml = <CandidateReplayEvidence datasets={rep.datasets} sampling={rep.sampling} candidateOnly={lightweight} />;
      } else if (!replayCases.length) {
        replayHtml = rep.error ? null : (
          <div className="text-xs text-muted-foreground">
            无可回放的案例（该候选未采样到可复现的会话轮次）。
          </div>
        );
      } else {
        replayHtml = (
          <>
            <ListViewport maxHeight="560px">
              {replayPager.items.map((cc, i) => {
          const b = cc.baseline || {};
          const a = cc.candidate || {};
          const instr = a.instruction || b.instruction || "";
          const turnNum = b.turn_num != null ? b.turn_num : a.turn_num;
          return (
            <div key={replayPager.start + i} className="mb-3 rounded-lg border border-border p-3.5">
              <div className="mb-2.5 text-xs text-muted-foreground">
                案例 {replayPager.start + i + 1} / {replayCases.length} &nbsp;·&nbsp; 会话{" "}
                {b.session_id || a.session_id || "?"} · 第 {turnNum ?? "?"} 轮
              </div>
              <div className="mb-2 text-xs">
                <div className="mb-1 text-[11px] font-semibold text-muted-foreground">
                  👤 复现指令
                </div>
                {instr || <span className="text-muted-foreground">（空）</span>}
              </div>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                <AbCol
                  head="🅰 基线（当前技能 / 无技能）"
                  branch={b}
                  body={replayOutput(b)}
                />
                <AbCol
                  head="🅱 候选（新技能）"
                  branch={a}
                  body={replayOutput(a)}
                />
              </div>
            </div>
          );
              })}
            </ListViewport>
            <PaginationControls {...replayPager} onPageChange={replayPager.setPage} />
          </>
        );
      }
      if (rep.error) {
        const label = lightweight ? "候选执行失败" : "回放失败";
        replayHtml = <>
          <div className="text-xs text-destructive">{label}：{rep.error}</div>
          {replayHtml}
        </>;
      }
    }

    const source = <>
        <div>
          <div className="mb-1.5 text-xs font-semibold text-muted-foreground">
            技能 / 动作
          </div>
          <div className="flex items-center gap-2">
            {candidateName(activeCand, activeEv, jobId)}
            <span className="text-muted-foreground">·</span>
            <Pill tone="blue">{action || "-"}</Pill>
          </div>
          <div className="mt-2 text-xs text-muted-foreground">{baselineLabel}</div>
          {activeCand?.latest_base_version ? (
            <p className="mt-2 text-xs text-muted-foreground">
              线上已到 v{activeCand.latest_base_version}。重新评估会先融合改动，再验证新的候选修订。
            </p>
          ) : activeCand?.baseline_fusion && (
            <p className="mt-2 text-xs text-muted-foreground">
              已从 v{activeCand.baseline_fusion.previous_version} 融合至 v{activeCand.baseline_fusion.version}。
            </p>
          )}
        </div>
        {activeCand?.routing_merge && <MergeSummary plan={activeCand.routing_merge} edited={!!activeCand.user_modified} />}
        {activeCand?.rationale && (
          <div>
            <div className="mb-1.5 text-xs font-semibold text-muted-foreground">进化理由</div>
            <div><EntityReferences text={activeCand.rationale} connectionId={activeCand.baseline?.connection_id} /></div>
          </div>
        )}
        <CandidateExecutionSources sources={activeCand?.execution_provenance} />
        {!!sourceIds.length && <ul className="flex flex-wrap gap-2 text-xs" aria-label="来源会话">
          {sourceIds.map(id => <li key={id}><SessionReference id={id} /></li>)}
        </ul>}
        {!activeCand?.execution_provenance?.length && !sourceIds.length && !activeCand?.rationale &&
          <p className="text-xs text-muted-foreground">未记录来源会话或进化理由。</p>}
        {!!activeCand?.source_datasets?.length && <ul className="flex flex-wrap gap-2 text-xs" aria-label="候选来源数据集">
          {activeCand.source_datasets.map(dataset => <li key={dataset.dataset_id}>
            <a className="workspace-related-link" href={`?view=datasets&dataset_purpose=candidate_source&dataset=${encodeURIComponent(dataset.dataset_id)}`}>
              {dataset.name}
            </a>
          </li>)}
        </ul>}
        {activeCand?.evidence_classification && (
          <div>
            <div className="mb-1.5 text-xs font-semibold text-muted-foreground">证据归属</div>
            <div className="flex flex-wrap gap-1.5">
              <Pill tone="green">
                团队 SOP {activeCand.evidence_classification.team_skill?.length || 0}
              </Pill>
              <Pill tone="blue">
                用户 Memory 候选 {activeCand.evidence_classification.user_memory?.length || 0}
              </Pill>
              <Pill tone="gray">
                当前任务 {activeCand.evidence_classification.task_requirement?.length || 0}
              </Pill>
              <Pill tone="gray">
                运行时问题 {activeCand.evidence_classification.agent_runtime?.length || 0}
              </Pill>
            </div>
            {(activeCand.evidence_classification.user_memory?.length || 0) > 0 && (
              <div className="mt-1.5 text-xs text-muted-foreground">
                Memory 项仅为候选，不会随团队 Skill 发布。
              </div>
            )}
          </div>
        )}
    </>;
    const validationSummary = activeEv && activeEv.status !== "blocked" && !publicationPending && !evaluationRunning && <>
        <div className="my-4 rounded-lg border border-border bg-surface-subtle p-3 text-xs">
          <div className="mb-1 flex items-center gap-1 font-semibold">
            {experienceOnly ? "参考经验检查" : reviewed ? "历史结果 · 未回放" : lightweight ? "候选执行结论" : "True Replay 客观结论"}
            {!experienceOnly && <InfoTip term="true-replay" />}
          </div>
          <Pill
            tone={
              canPublish
                ? "green"
                : decisionPolicy.verdict === "reject"
                ? "red"
                : "amber"
            }
          >
            {publicationPending ? "正在发布，保留原验证结论" : evaluationRunning ? "正在评估，等待新结果"
              : experienceOnly ? canPublish ? "轻量检查通过，请确认内容仍为按需参考" : "轻量检查未通过"
              : reviewed ? "需要完成回放验证"
              : historicalReplay ? `候选满足 Checklist：${rep.candidate_completed || 0}/${rep.total || 0} 个场景`
              : lightweight ? checklistPassed ? "基础验证通过" : "候选尚未完成本次验证范围"
              : decisionPolicy.decision_basis === "replay_case_regressed" ? "存在已确认退化的回放用例"
              : rep.error ? "回放失败，无法确定"
              : decisionPolicy.decision_basis === "replay_case_evidence_unavailable" ? "部分用例缺少可比证据，无法判定是否退化"
              : decisionPolicy.decision_basis === "methodology_cases_unavailable" ? "部分方法用例无法准备，验证不完整"
              : !checklistPassed ? "Checklist 未完成判定或未全部满足，无法确定"
              : !runtimePassed ? "MA 目标验证未通过，无法确定"
              : decisionPolicy.decision_basis === "current_improved_no_regression" ? "当次来源用例有改善，历史回归用例无退化"
              : decisionPolicy.decision_basis === "current_improvement_not_demonstrated" ? "未证明当次来源用例有改善"
              : decisionPolicy.decision_basis === "interaction_turns_decreased"
              ? "轮次下降，直接判定正向"
              : decisionPolicy.decision_basis === "interaction_turns_increased"
              ? "轮次上升，判定负向"
              : decisionPolicy.decision_basis === "secondary_metrics_decreased"
              ? "轮次持平，工具调用 / Token 改善"
              : decisionPolicy.decision_basis === "secondary_metrics_increased"
              ? "轮次持平，工具调用 / Token 有增加"
              : "三项持平 / 数据不完整"}
          </Pill>
          {historicalReplay && <div className="mt-2 text-muted-foreground">
            以原会话为对照，只重跑候选。轮次差异用于观察，不用于判定受控 A/B 的发布门禁。
          </div>}
          {!historicalReplay && !reviewed && !lightweight && !evaluationRunning && rep.comparison && (
            <div className="mt-2">
              A/B 实测：{{
                baseline: "基线表现更好",
                candidate: "候选表现更好",
                tie: "两边持平",
                mixed: "各有优劣",
                inconclusive: "证据不足，无法比较",
              }[rep.comparison.winner]}
            </div>
          )}
          {(reviewed || lightweight) && <div className="mt-2 space-y-1 text-muted-foreground">
            <div>验证范围：{rep.validation_scope || rep.assessment?.scope || "未声明"}</div>
            <div>候选已完成 {rep.candidate_completed || 0} 个场景 · A/B 效率：
              {rep.ab_verdict === "accept" ? "改善" : rep.ab_verdict === "reject" ? "退化" : "未判定"}</div>
            {rep.assessment?.evidence_refs?.length ? <div>Evidence：{rep.assessment.evidence_refs.join("、")}</div> : null}
          </div>}
        </div>

        {!reviewed && <><SecTitle>
          {checklistPassed ? "✅" : "⚠"} Checklist 门禁
          <InfoTip term="checklist" />
        </SecTitle>
        <ChecklistEvidence
          candidate={rep.checklist?.candidate}
          baseline={rep.checklist?.baseline}
          cases={
            replayCases
              .map((cc) => cc.candidate?.checklist_report)
              .filter(Boolean) as WorkbenchChecklistReport[]
          }
        />
        </>}

        {Object.keys(efficiencyDimensions).length > 0 && checklistPassed && (
          <>
            <SecTitle>
              ⚡ A/B 效率对比
              <InfoTip term="baseline-candidate" />
            </SecTitle>
            <div
              role="region"
              aria-label="A/B 效率汇总"
              className="overflow-x-auto rounded-lg border border-border"
            >
              <EfficiencyTable efficiency={rep.efficiency} />
            </div>
          </>
        )}
        {!checklistPassed && Object.keys(efficiencyDimensions).length > 0 && (
          <div className="text-xs text-muted-foreground">双方全部 Checklist 满足后才比较效率指标。</div>
        )}
    </>;
    const changes = <>
        {!readOnly && jobId && activeCand?.candidate_revision && changeGroups.length > 1 && (
          <CandidateChangeSelection key={`${jobId}:${activeCand.candidate_revision}`} jobId={jobId}
            revision={activeCand.candidate_revision} groups={changeGroups} onDirtyChange={setSelectingChanges}
            disabled={editing || saving || rejecting || evaluationRunning || publicationPending || !!activeCand.latest_base_version}
            onApplied={detail => {
              setSelectingChanges(false);
              setOverride(detail);
              setConfirmationReason("");
              onUpdated?.(detail);
              toastOk("已保存所选改动", "请验证新修订后再发布");
            }} />
        )}
        {!readOnly && !evaluationRunning && changeGroups.length < 2 && changedFiles.length > 0
          && <p className="text-xs text-muted-foreground">此候选没有可独立采纳的改动组，可审阅整个技能包。</p>}
        {changeSelections.length > 0 && <details className="mb-3 rounded-lg border border-border p-3 text-xs">
          <summary className="cursor-pointer font-semibold">改动采纳记录</summary>
          <ul className="mt-2 space-y-2">
            {changeSelections.map(row => <li key={row.revision}>
              修订 {row.from_revision} → {row.revision}：采纳 {row.selected.map(group => group.title).join("、")}；
              未采纳 {row.excluded.map(group => group.title).join("、")}。
            </li>)}
          </ul>
        </details>}
        <SecTitle>
          技能包变更
          <InfoTip term="bundle" />
        </SecTitle>
        <div className="mb-3 flex flex-wrap gap-2">
            {bundleDiff && (
              <Pill tone="blue">变更 {bundleDiff.changed_count || changedFiles.length} 个文件</Pill>
            )}
            <Pill tone={staticValidation ? staticValidation.passed ? "green" : "red" : "gray"}>
              {staticValidation ? `静态检查${staticValidation.passed ? "通过" : "失败"}` : "未记录静态检查"}
            </Pill>
        </div>
        {staticValidation?.errors?.length ? (
          <div className="mb-3 rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-xs text-destructive">
            {staticValidation.errors.join("\n")}
          </div>
        ) : null}
        {changedFiles.length > 0 && (
          <div className="mb-3 space-y-2">
            {changedFiles.map((file) => (
              <details key={file.path} className="rounded-lg border border-border p-3">
                <summary className="flex cursor-pointer items-center gap-2 text-xs font-semibold">
                  <Pill tone={file.status === "deleted" ? "red" : file.status === "added" ? "green" : "blue"}>
                    {file.status}
                  </Pill>
                  <span className="mono min-w-0">{file.path}</span>
                </summary>
                {changeReasons.get(file.path) && (
                  <div className="mt-2 text-xs text-muted-foreground">
                    <EntityReferences text={changeReasons.get(file.path) || ""}
                      connectionId={activeCand?.baseline?.connection_id} />
                  </div>
                )}
                {file.diff ? (
                    <UnifiedDiffView diff={/\.m(?:d|arkdown|dx)$/i.test(file.path)
                      ? readableExperienceLinks(file.diff) : file.diff} className="mt-2 max-h-[360px]" />
                ) : (
                  <div className="mt-2 text-xs text-muted-foreground">
                    二进制文件或无可展示文本差异，{file.old_size || 0} → {file.new_size || 0} bytes
                  </div>
                )}
              </details>
            ))}
          </div>
        )}
        <details className="rounded-lg border border-border px-3 py-2">
          <summary className="cursor-pointer text-xs font-semibold">查看基线 SKILL.md · {baselineLabel}</summary>
          <div className="mt-2"><SkillMdBlock title="基线原文" body={currentMd || missingCurrentText} /></div>
        </details>
        <div className="rounded-lg border border-border bg-surface-subtle p-3">
          <div className="mb-2 flex items-center justify-between gap-2">
            <div className="text-xs font-semibold text-muted-foreground">
              候选 SKILL.md
              <span className="ml-2 font-normal">
                相对基线版本的改动已高亮：<span className="text-[#1a7f37]">绿 = 新增</span>
                {" / "}
                <span className="text-[#cf222e]">红 = 删除</span>
              </span>
            </div>
            {!readOnly && !editing && (
              <Button variant="outline" size="sm" disabled={publicationPending || evaluationRunning || selectingChanges} onClick={startEdit}>
                编辑
              </Button>
            )}
          </div>
          {editing ? (
            <div className="space-y-2.5 rounded-md border border-border bg-background p-3">
              <div className="grid gap-2.5 sm:grid-cols-2">
                <label className="block text-xs text-muted-foreground">
                  name
                  <Input
                    className="mt-1 text-xs"
                    value={draft.name}
                    onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                  />
                </label>
                <label className="block text-xs text-muted-foreground">
                  category
                  <Input
                    className="mt-1 text-xs"
                    value={draft.category}
                    onChange={(e) => setDraft({ ...draft, category: e.target.value })}
                  />
                </label>
              </div>
              <label className="block text-xs text-muted-foreground">
                description
                <Textarea
                  className="mt-1 text-xs"
                  rows={2}
                  value={draft.description}
                  onChange={(e) => setDraft({ ...draft, description: e.target.value })}
                />
              </label>
              <label className="block text-xs text-muted-foreground">
                正文 content
                <Textarea
                  className="mt-1 font-mono text-[11px]"
                  rows={16}
                  value={draft.content}
                  onChange={(e) => setDraft({ ...draft, content: e.target.value })}
                />
              </label>
              <div className="flex flex-wrap items-center gap-2">
                <Button size="sm" disabled={saving || !draft.name.trim()} onClick={saveEdit}>
                  {saving ? "保存中…" : "保存"}
                </Button>
                <Button variant="outline" size="sm" disabled={saving} onClick={() => setEditing(false)}>
                  取消
                </Button>
                <span className="text-xs text-muted-foreground">
                  保存后将清除已缓存的评估结果，需重新评估后再发布。
                </span>
              </div>
            </div>
          ) : (
            <InlineDiffView
              current={readableExperienceLinks(currentMd)}
              candidate={readableExperienceLinks(candidateMd || "（无候选内容）")}
              className="max-h-[420px]"
            />
          )}
        </div>
    </>;
    const validation = <>
        {validationSummary}
        {activeEv && !publicationPending && !evaluationRunning && <SecTitle>{experienceOnly ? "参考经验检查明细" : reviewed ? "历史评估明细" : historicalReplay
          ? "回放明细（原会话 vs 候选）" : lightweight ? "候选执行明细" : "🔁 A/B 回放明细（基线 vs 候选）"}</SecTitle>}
        {experienceOnly && !publicationPending && !evaluationRunning && activeEv?.status !== "blocked"
          ? <div className="text-xs text-muted-foreground">本次只改动经验目录中的 Markdown，无需 A/B 回放。</div> : replayHtml}
        {!evaluationRunning && !publicationPending && activeEv?.replay_details_omitted && <Button variant="outline" size="sm" disabled={replayLoading} onClick={loadReplay}>
          {replayLoading ? "正在加载完整回放…" : "加载完整回放证据"}
        </Button>}
        {replayError && <div role="alert" className="text-xs text-destructive">{replayError}</div>}

        {activeEv && <div className="mt-3.5 flex items-center gap-2">
          {!readOnly && (
            <Button
              variant="outline"
              size="sm"
              disabled={evaluationRunning || publicationPending || editing || replayBlocked || selectingChanges}
              onClick={() => {
                setOverride(null);
                onEvaluate(true, experienceOnly ? "auto" : "full_ab");
              }}
            >
              {evaluationRunning ? "评估中…" : experienceOnly ? "重新检查参考经验" : "重新执行 A/B 评估"}
            </Button>
          )}
          <span className="text-xs text-muted-foreground">
            {readOnly ? "历史候选只读展示" : publicationPending ? "正在发布" : evaluationRunning ? "正在评估" : "已保存的评估结果"}
          </span>
        </div>}
        {!readOnly && !publicationPending && !evaluationRunning && <ReplayBlockerNotice blockers={blockers} />}
        {selectingChanges && <p className="text-xs text-muted-foreground">请先应用或取消所选改动。</p>}
        {presentation === "page" && jobId && <details className="candidate-history-disclosure"
          onToggle={event => setHistoryExpanded(event.currentTarget.open)}>
          <summary>历史回放批次</summary>
          <CandidateReplayHistory key={jobId} candidateId={jobId} active={open && historyExpanded} validating={evaluationRunning} />
        </details>}
    </>;
    bodyInner = <div className="candidate-steps">
      <ReviewStep number="01" title="来源">{source}</ReviewStep>
      <ReviewStep number="02" title="改动">{changes}</ReviewStep>
      <ReviewStep number="03" title="验证">{validation}</ReviewStep>
    </div>;
  }

  const loaded = activeCand && !detailLoading && !detailError && !activeEv?.summary_only;
  const decisionStatus = activeCand?.review_status || activeCand?.decision?.status;
  const publishedVersion = activeCand?.published_version ?? activeCand?.decision?.version;
  const decidedAt = activeCand?.decided_at || activeCand?.decision?.decided_at;
  const recordedTime = decidedAt && Number.isFinite(Date.parse(decidedAt))
    ? new Date(decidedAt).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false }) : "";
  const content = <>
        {bodyInner}
        {loaded && <ReviewStep number="04" title="发布">
          <div className="candidate-release-state">
            {decisionStatus === "published" ? <Pill tone="green">{publishedVersion == null ? "已发布 · 版本未记录" : `已发布 · v${publishedVersion}`}</Pill>
              : decisionStatus === "rejected" ? <Pill tone="red">已驳回</Pill>
              : decisionStatus === "archived" ? <Pill tone="gray">已归档</Pill>
              : publicationPending ? <Pill tone="blue">发布中</Pill> : <Pill tone="gray">尚未发布</Pill>}
            {recordedTime && <span>{recordedTime} · 北京时间</span>}
            {(activeCand.decision_reason || activeCand.decision?.reason) && <p>{activeCand.decision_reason || activeCand.decision?.reason}</p>}
          </div>
          {activeCand.publication && <PublicationRecord record={activeCand.publication} />}
          {!readOnly && onPublish && <div className="candidate-release-actions">
            <Button disabled={evaluationRunning || publicationPending || editing || rejecting || selectingChanges || !canPublish}
              onClick={() => publish("auto")}>
              {publicationPending ? "发布中…" : experienceOnly ? "发布参考经验" : "按验证结论发布"}
            </Button>
            <Button variant="outline"
              disabled={evaluationRunning || publicationPending || editing || rejecting || selectingChanges
                || selectedRevisionNeedsValidation || Boolean(activeCand.latest_base_version)
                || !activeCand.candidate_revision}
              title="保留实际回放结论，发布当前内容"
              onClick={() => publish("confirm")}>人工确认发布</Button>
            {onReject && <Button variant="ghost" className="text-destructive" disabled={evaluationRunning || publicationPending || editing || rejecting || selectingChanges}
              onClick={async () => {
                setRejecting(true);
                try { await onReject(); } finally { setRejecting(false); }
              }}>{rejecting ? "驳回中…" : "驳回候选"}</Button>}
            {publishError && <p role="alert" className="w-full text-sm text-destructive">{publishError}</p>}
          </div>}
          {!readOnly && selectedRevisionNeedsValidation && <p className="text-xs text-muted-foreground">所选改动需完成当前修订的验证后才能发布。</p>}
          {!readOnly && onPublish && <label className="mt-2 block text-xs text-muted-foreground">
            人工确认理由（选填）
            <Textarea value={confirmationReason} onChange={event => setConfirmationReason(event.target.value)}
              disabled={publicationPending || evaluationRunning} maxLength={2000}
              placeholder="例如：人工复核发现裁判漏看了成片字幕" className="mt-1" />
          </label>}
          <CandidateTargets skillName={candidateName(activeCand, activeEv, jobId)}
            canManage={!readOnly && !publicationPending && !evaluationRunning}
            matrix={activeEv?.replay?.runtime_gate?.target_matrix} />
        </ReviewStep>}
        {showFeedback && jobId && (
          <div className="candidate-feedback-panel rounded-lg border border-border p-3">
            <div className="mb-2 text-xs font-semibold text-muted-foreground">用户标记</div>
            <CandidateFeedbackControls
              key={jobId}
              jobId={jobId}
              feedback={cand?.feedback ?? activeCand?.feedback}
              readOnly={readOnly}
              showHistory
              onSaved={onFeedbackSaved}
            />
          </div>
        )}
  </>;
  const name = candidateName(activeCand, activeEv, jobId);
  const operationError = loaded && !publicationPending && !evaluationRunning && activeCand.operation_error;
  const operationNotice = operationError && !publishError && <p className="candidate-operation-notice" role="alert">
    {operationError.phase === "publish" ? "上次发布失败" : "上次验证失败"}
    {operationError.code ? `（${operationError.code}）` : "，服务未返回具体原因"}。
    {!readOnly && (operationError.phase === "publish" ? "可前往「发布」重试。" : "可前往「验证」重试。")}
  </p>;
  if (presentation === "page") return open ? <article className="workspace-page candidate-detail-page">
    <header className="candidate-detail-heading">
      <Button variant="ghost" size="sm" onClick={onClose}><ArrowLeft size={15} aria-hidden="true" />{backLabel}</Button>
      <div className="workspace-kicker">SKILL CANDIDATE</div>
      <h1>{name}</h1>
      {loaded && <div className="candidate-heading-summary">
        <p>{baselineLabel}{activeCand.candidate_revision ? ` · 候选 r${activeCand.candidate_revision}` : ""}</p>
        {publicationPending ? <Pill tone="blue">发布中</Pill>
          : evaluationRunning ? <Pill tone="blue">{activeCand.replay_progress?.waiting_for_ma ? "等待 MA 回放" : "验证中"}</Pill>
          : decisionStatus === "published" ? <Pill tone="green">{publishedVersion == null ? "已发布" : `正式 v${publishedVersion}`}</Pill>
          : decisionStatus === "rejected" ? <Pill tone="red">已驳回</Pill>
          : decisionStatus === "archived" ? <Pill tone="gray">已归档</Pill>
          : activeEv?.status === "blocked" ? <Pill tone="amber">验证受阻</Pill>
          : canPublish ? <Pill tone="green">验证通过 · 待发布</Pill>
          : <Pill tone="amber">{activeEv ? "待评审" : "待验证"}</Pill>}
      </div>}
      {loaded && <nav className="candidate-detail-index" aria-label="候选详情目录">
        {["来源", "改动", "验证", "发布"].map((label, idx) => <button key={label} type="button"
          onClick={() => document.getElementById(`candidate-step-0${idx + 1}`)?.scrollIntoView({ block: "start" })}>
          <span aria-hidden="true">0{idx + 1}</span>{label}
        </button>)}
      </nav>}
    </header>
    {operationNotice}
    {content}
  </article> : null;
  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="candidate-detail-modal max-h-[92vh] w-[calc(100vw-24px)] min-w-0 !max-w-[1440px] overflow-x-hidden overflow-y-auto p-4 sm:p-5">
        <DialogHeader>
          <div className="workspace-kicker">SKILL REVIEW / EVIDENCE</div>
          <DialogTitle>评估详情 · {name}</DialogTitle>
        </DialogHeader>
        {operationNotice}
        {content}
      </DialogContent>
    </Dialog>
  );
}

function SkillMdBlock({ title, body }: { title: string; body: string }) {
  return (
    <div className="rounded-lg border border-border bg-surface-subtle p-3">
      <div className="mb-2 text-xs font-semibold text-muted-foreground">{title}</div>
      <pre className="max-h-[360px] overflow-auto whitespace-pre-wrap text-[11px]">{readableExperienceLinks(body)}</pre>
    </div>
  );
}

function AbCol({
  head,
  branch,
  body,
}: {
  head: string;
  body?: string;
  branch: ReplaySide;
}) {
  return (
    <div className="min-w-0 rounded-md border border-border bg-surface-subtle px-2.5 py-2.5">
      <div className="mb-1.5 text-[11px] font-semibold text-muted-foreground">
        {head}
      </div>
      <div className="mb-2 flex flex-wrap gap-2 text-[11px] text-muted-foreground">
        <span>轮次 {metricText(branch.interaction_turns)}</span>
        <span>工具 {metricText(branch.tool_call_count)}</span>
        <span>Token {metricText(branch.total_tokens)}</span>
      </div>
      <div className="max-h-[200px] overflow-auto text-xs leading-normal whitespace-pre-wrap break-words">
        {body || <span className="text-muted-foreground">（无输出）</span>}
      </div>
    </div>
  );
}

function metricText(value: number | "unavailable" | null | undefined) {
  return typeof value === "number" && Number.isFinite(value) ? value.toLocaleString() : "不可用";
}

/** Aggregated reports carry one entry per replay case under reports[]. */
function checklistCases(report?: WorkbenchChecklistReport): WorkbenchChecklistReport[] {
  if (!report) return [];
  if (report.reports?.length) return report.reports;
  if (report.items?.length) return [report];
  return [];
}

/**
 * True Replay Checklist verdicts for the candidate skill, item by item — the
 * gate evidence a reviewer needs in order to confirm that "通过校验" is real.
 * Falls back to per-case reports when the aggregated report is missing.
 */
function ChecklistEvidence({
  candidate,
  baseline,
  cases,
}: {
  candidate?: WorkbenchChecklistReport;
  baseline?: WorkbenchChecklistReport;
  cases: WorkbenchChecklistReport[];
}) {
  const aggregated = checklistCases(candidate);
  const reports = aggregated.length ? aggregated : cases;
  if (!reports.length) {
    return (
      <div className="rounded-lg border border-border bg-surface-subtle p-3 text-xs text-muted-foreground">
        缺少 Checklist 判定，无法确认任务完成；不能按回放发布。
      </div>
    );
  }
  const total = candidate?.total ?? reports.reduce((sum, r) => sum + (r.total || 0), 0);
  const satisfied =
    candidate?.satisfied_count ?? reports.reduce((sum, r) => sum + (r.satisfied_count || 0), 0);
  const allSatisfied = candidate?.all_satisfied ?? reports.every((r) => r.all_satisfied);
  const judgementComplete = candidate?.judge !== "unavailable"
    && reports.every(report => report.judge !== "unavailable"
      && (report.items || []).every(item => typeof item.satisfied === "boolean"));
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <Pill tone={!judgementComplete ? "amber" : allSatisfied ? "green" : "red"}>
          {!judgementComplete ? "判定不完整" : allSatisfied ? "全部满足" : `未满足 ${Math.max(total - satisfied, 0)} 项`}
        </Pill>
        <span className="text-muted-foreground">
          候选满足 {satisfied}/{total} 项
          {reports.length > 1 ? ` · 覆盖 ${reports.length} 个回放案例` : ""}
        </span>
        {baseline && (baseline.total || 0) > 0 && (
          <span className="text-muted-foreground">
            （基线满足 {baseline.satisfied_count ?? 0}/{baseline.total} 项）
          </span>
        )}
      </div>
      <ListViewport maxHeight="360px">
        {reports.map((report, index) => {
          // Unmet items first: they are what the reviewer has to judge.
          const items = [...(report.items || [])].sort(
            (a, b) => Number(!!a.satisfied) - Number(!!b.satisfied)
          );
          return (
            <div key={index} className="mb-2 rounded-lg border border-border p-2.5">
              {reports.length > 1 && (
                <div className="mb-1.5 text-[11px] font-semibold text-muted-foreground">
                  案例 {index + 1} · 满足 {report.satisfied_count ?? 0}/{report.total ?? 0}
                </div>
              )}
              <div className="space-y-1">
                {items.map((item, itemIndex) => (
                  <div
                    key={item.id || itemIndex}
                    className="flex items-start gap-2 rounded border border-border px-2.5 py-2 text-[11px]"
                  >
                    <Pill tone={item.satisfied === true ? "green" : item.satisfied === false ? "amber" : "gray"}>
                      {item.satisfied === true ? "满足" : item.satisfied === false ? "未满足" : "未判定"}
                    </Pill>
                    <div className="min-w-0">
                      <div>
                        {item.id && <span className="mono text-muted-soft">{item.id} </span>}
                        {item.text}
                      </div>
                      {item.evidence && (
                        <div className="mt-1 text-muted-foreground">{item.evidence}</div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          );
        })}
      </ListViewport>
    </div>
  );
}
