import { api } from "@/api/client";
import { EntityReferences } from "@/components/EntityReferences";
import {
Empty,
PaginationControls,
Panel,
Pill,
} from "@/components/common";
import { WorkspaceHero, WorkspaceMetrics } from "@/components/WorkspaceSections";
import { Button } from "@/components/ui/button";
import { type EvalResult } from "@/features/replay/api/client";
import { hydrateCandidates,mergeCandidateFeedback,recordedCandidateEvaluation,recordedStaticValidation,type Candidate,type CandidateFeedback,type CandidateRejection } from "@/features/skills/api/client";
import { runSkillCommand } from "@/features/skills/api/skillJobs";
import { candidateBaseline } from "@/features/skills/provenance";
import CandidateFeedbackControls from "@/features/skills/dashboard/CandidateFeedback";
import CandidateModal from "@/features/skills/dashboard/CandidateModal";
import ReplayBlockerNotice from "@/features/skills/dashboard/ReplayBlockerNotice";
import { candidateExperiencePaths } from "@/features/skills/experiencePaths";
import CandidateRejectDialog from "./CandidateRejectDialog";
import PublicationRecord from "./PublicationRecord";
import SkillConsolidation from "./SkillConsolidation";
import { toastErr,toastOk } from "@/lib/toast";
import { useCallback,useEffect,useRef,useState,type ReactNode } from "react";
import { ArrowUpRight, CheckCircle2, ClipboardCheck, FileDiff, FlaskConical, RefreshCw } from "lucide-react";

function candidateName(c: Candidate): string {
  return c.skill_name || c.candidate_skill_name || c.candidate_skill?.name || c.job_id;
}

function mergeCandidateDetail(items: Candidate[], detail: Candidate): Candidate[] {
  const found = items.some((item) => item.job_id === detail.job_id);
  if (!found) return [detail, ...items];
  return items.map((item) => (
    item.job_id === detail.job_id ? { ...item, ...detail } : item
  ));
}

function replayIssue(ev?: EvalResult): string {
  if (!ev) return "";
  if (ev.status === "blocked") return ev.replay?.reason || "回放输入不完整";
  if (ev.replay?.validation_method === "candidate_execution"
    && ev.replay?.basic_validation?.status === "passed" && ev.recommended_publish) return "";
  if (ev.replay?.error) return ev.replay.error;
  for (const item of ev.replay?.cases || []) {
    const err = ev.replay?.validation_method === "candidate_execution"
      ? item.candidate?.error : item.baseline?.error || item.candidate?.error;
    if (err) return err;
  }
  return "";
}

type CandidateScope = "open" | "processed" | "published";
const PAGE_SIZE = 20;
const decisionTime = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", dateStyle: "short", timeStyle: "short", hour12: false,
});

function candidateReviewStatus(c: Candidate): string {
  return c.review_status || c.decision?.status || "open";
}

function isProcessedCandidate(c: Candidate | null): boolean {
  if (!c) return false;
  return ["published", "rejected", "archived", "deleted"].includes(candidateReviewStatus(c));
}

function candidateStatusBadge(c: Candidate): ReactNode {
  const status = candidateReviewStatus(c);
  if (status === "published") return <Pill tone="green">已发布</Pill>;
  if (status === "rejected") return <Pill tone="red">已驳回</Pill>;
  if (status === "archived") return <Pill tone="gray">已归档</Pill>;
  if (status === "deleted") return <Pill tone="gray">已删除</Pill>;
  if (status === "validating") return <Pill tone="blue">{c.publication_pending ? "发布中" : "评估中"}</Pill>;
  if (status === "open") return <Pill tone="amber">待处理</Pill>;
  return <Pill tone="gray">{status || "未知"}</Pill>;
}

function verificationResult(ev: EvalResult) {
  const replay = ev.replay;
  if (replay?.validation_method === "experience_review") return <Pill tone="amber">历史结果 · 未回放</Pill>;
  if (replay?.validation_method === "candidate_execution" && replay.basic_validation?.status === "passed") {
    return <Pill tone="blue">候选执行验证 · 未对比</Pill>;
  }
  if (replay?.validation_method === "full_ab" && replay.ab_verdict === "accept" && (replay.ab_completed ?? 0) > 0) {
    return <Pill tone="green">指标改善</Pill>;
  }
  if (ev.status === "blocked" || replay?.verdict === "inconclusive") return <Pill tone="amber">无法确定</Pill>;
  if (replay?.verdict === "reject") return <Pill tone="red">未通过</Pill>;
  if (replay?.verdict === "accept" || ev.recommended_publish) return <Pill tone="green">验证通过</Pill>;
  return <Pill tone="amber">无法确定</Pill>;
}

function shortTime(value?: string): string {
  const date = Date.parse(value || "");
  return Number.isFinite(date) ? `${decisionTime.format(date)} · 北京时间` : "";
}

export default function CandidateReviewView({ active, canManage = false, initialCandidateId, initialScope = "open",
  onSelectCandidate, onOpenHistory }: {
  active: boolean;
  canManage?: boolean;
  initialCandidateId?: string;
  initialScope?: CandidateScope;
  onSelectCandidate?: (jobId: string | undefined, scope: CandidateScope) => void;
  onOpenHistory?: () => void;
}) {
  const [cands, setCands] = useState<Candidate[]>([]);
  const [evalCache, setEvalCache] = useState<Record<string, EvalResult>>({});
  const [evaluating, setEvaluating] = useState<Record<string, boolean>>({});
  const [localJobId, setOpenJobId] = useState<string | null>(null);
  const openJobId = onSelectCandidate ? initialCandidateId ?? null : localJobId;
  const inDetail = Boolean(onSelectCandidate && openJobId);
  const [scope, setScope] = useState<CandidateScope>(initialScope);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [listError, setListError] = useState("");
  const [loading, setLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState<Record<string, boolean>>({});
  const [detailErrors, setDetailErrors] = useState<Record<string, string>>({});
  const evaluatingRef = useRef<Record<string, boolean>>({});
  const detailSequence = useRef<Record<string, number>>({});
  const listSequence = useRef(0);
  // job_id -> last loaded full candidate detail; polled list items are
  // rehydrated from this so an open modal never loses its content.
  const candDetailRef = useRef<Record<string, Candidate>>({});
  evaluatingRef.current = evaluating;

  const loadCandidateDetail = useCallback(async (jobId: string, quiet = false) => {
    const sequence = (detailSequence.current[jobId] || 0) + 1;
    detailSequence.current[jobId] = sequence;
    if (!quiet) {
      setDetailLoading(m => ({ ...m, [jobId]: true }));
      setDetailErrors(m => ({ ...m, [jobId]: "" }));
    }
    try {
      const fetched = await api<Candidate>(
        `/api/skill-candidates/${encodeURIComponent(jobId)}/detail?include_replay=false`
      );
      if (sequence !== detailSequence.current[jobId]) return null;
      const savedFeedback = candDetailRef.current[jobId]?.feedback;
      const detail = savedFeedback ? mergeCandidateFeedback(fetched, savedFeedback) : fetched;
      candDetailRef.current[jobId] = detail;
      setCands((items) => mergeCandidateDetail(items, detail));
      setEvalCache(m => {
        const next = { ...m };
        if (detail.evaluation) next[jobId] = detail.evaluation;
        else delete next[jobId];
        return next;
      });
      setDetailErrors(m => m[jobId] ? { ...m, [jobId]: "" } : m);
      return detail;
    } catch (e: any) {
      if (!quiet && sequence === detailSequence.current[jobId]) {
        setDetailErrors(m => ({ ...m, [jobId]: e.message || "详情请求失败" }));
      }
      return null;
    } finally {
      if (sequence === detailSequence.current[jobId]) {
        setDetailLoading(m => ({ ...m, [jobId]: false }));
      }
    }
  }, []);

  const openCandidate = useCallback((jobId: string) => {
    if (onSelectCandidate) onSelectCandidate(jobId, scope);
    else {
      setOpenJobId(jobId);
      void loadCandidateDetail(jobId);
    }
  }, [loadCandidateDetail, onSelectCandidate, scope]);

  useEffect(() => {
    if (!active || !initialCandidateId) return;
    if (!inDetail) setOpenJobId(initialCandidateId);
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll(jobId: string, quiet = false) {
      const detail = await loadCandidateDetail(jobId, quiet);
      if (!stopped && (!detail || !isProcessedCandidate(detail))) {
        timer = setTimeout(() => void poll(jobId, !!candDetailRef.current[jobId]),
          detail?.review_status === "validating" || evaluatingRef.current[jobId] ? 5000 : 15000);
      }
    }
    void poll(initialCandidateId);
    return () => { stopped = true; clearTimeout(timer); };
  }, [active, initialCandidateId, inDetail, loadCandidateDetail]);

  // After an in-modal edit the backend bumps the candidate revision and drops
  // the cached evaluation, so clear the local cache and adopt the fresh detail.
  const handleCandidateUpdated = useCallback(async (detail: Candidate) => {
    detailSequence.current[detail.job_id] = (detailSequence.current[detail.job_id] || 0) + 1;
    candDetailRef.current[detail.job_id] = detail;
    setCands((items) => mergeCandidateDetail(items, detail));
    setEvalCache((m) => {
      const n = { ...m };
      delete n[detail.job_id];
      return n;
    });
  }, []);

  const handleFeedbackSaved = useCallback((jobId: string, feedback: CandidateFeedback) => {
    candDetailRef.current[jobId] = mergeCandidateFeedback(candDetailRef.current[jobId] ?? { job_id: jobId }, feedback);
    setCands((items) => items.map((item) => item.job_id === jobId ? mergeCandidateFeedback(item, feedback) : item));
  }, []);

  const evaluate = useCallback(async (jobId: string, force: boolean, method: "auto" | "full_ab" = "auto") => {
    if (evaluatingRef.current[jobId]) return;
    evaluatingRef.current[jobId] = true;
    setEvaluating((m) => ({ ...m, [jobId]: true }));
    if (force) toastOk("已开始重新评估", "将按改动影响选择验证方式，任务在后台执行");
    try {
      const r = await runSkillCommand<EvalResult & { status?: string }>(
        `/api/skill-candidates/${encodeURIComponent(jobId)}/evaluate${force ? "?refresh=true" : ""}`,
        { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ validation_method: method }) }
      );
      if (r && r.status !== "not_found") {
        setEvalCache((m) => ({ ...m, [jobId]: r }));
        if (force) {
          const issue = replayIssue(r);
          toastOk(
            "重新评估完成",
            issue
              ? `回放存在问题：${issue}`
                : r.replay?.verdict === "inconclusive"
                  ? "回放证据不足，请查看 Checklist 完成情况和评估详情"
              : r.recommended_publish
                ? "基础验证通过，可采纳"
                : "验证未通过或证据不足"
          );
        }
      }
    } catch (e: any) {
      toastErr("评估失败", e.message);
    } finally {
      if (inDetail) await loadCandidateDetail(jobId, true);
      evaluatingRef.current[jobId] = false;
      setEvaluating((m) => ({ ...m, [jobId]: false }));
    }
  }, [inDetail, loadCandidateDetail]);

  const refresh = useCallback(async () => {
    if (inDetail) return;
    const sequence = ++listSequence.current;
    setLoading(true);
    setListError("");
    try {
      const query = `?compact=true&scope=${scope}${page > 1 ? `&offset=${(page - 1) * PAGE_SIZE}` : ""}`;
      const data = await api<{ candidates: Candidate[]; total?: number }>(`/api/skill-candidates${query}`);
      if (sequence !== listSequence.current) return;
      const next = hydrateCandidates(data.candidates || [], candDetailRef.current);
      setCands(next);
      setTotal(data.total ?? next.length);
      if (data.total != null && page > 1 && data.total <= (page - 1) * PAGE_SIZE) {
        setPage(Math.max(1, Math.ceil(data.total / PAGE_SIZE)));
      }
    } catch (e: any) {
      if (sequence === listSequence.current) setListError(e.message || "暂时无法读取候选列表");
    } finally {
      if (sequence === listSequence.current) setLoading(false);
    }
  }, [inDetail, page, scope]);

  useEffect(() => {
    if (!active || inDetail) return;
    void refresh();
    const timer = setInterval(() => void refresh(), 15_000);
    return () => { clearInterval(timer); listSequence.current++; };
  }, [active, inDetail, refresh]);

  async function validate(jobId: string, mode: "auto" | "confirm", revision?: number, reason?: string) {
    if (!window.confirm(mode === "confirm" ? "确认按当前内容发布，并保留实际回放结论？" : "确认按当前审核结论发布该候选？")) return;
    try {
      const r = await runSkillCommand<{
        status?: string; version?: number; accepted?: boolean; reason?: string;
        evaluation?: EvalResult; feedback?: CandidateFeedback; deployment_status?: string;
      }>(
        `/api/skill-candidates/${encodeURIComponent(jobId)}/validate`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ mode, ...(revision ? { candidate_revision: revision } : {}),
            ...(reason ? { confirmation_reason: reason } : {}) }),
        }
      );
      if (r.accepted === false || ["stale", "rejected", "inconclusive", "blocked"].includes(r.status || "")) {
        throw new Error(r.reason || r.evaluation?.replay?.reason || `发布未完成：${r.status || "未通过发布门禁"}`);
      }
      if (r.feedback) handleFeedbackSaved(jobId, r.feedback);
      if (inDetail) {
        const detail = await loadCandidateDetail(jobId, true);
        if (candidateReviewStatus(detail ?? { job_id: jobId }) !== "published") {
          throw new Error("暂未读到正式发布记录，请稍后刷新详情。");
        }
        const version = detail?.published_version ?? detail?.decision?.version ?? r.version;
        const state = r.deployment_status === "bound" ? "已发布并挂载"
          : r.deployment_status === "unbound" ? "已发布，未挂载" : "已发布";
        toastOk(state, version != null ? `v${version}` : undefined);
        return;
      }
      setCands(items => items.filter(item => item.job_id !== jobId));
      toastOk("发布结果", (r.status || "done") + (r.version ? ` (v${r.version})` : ""));
      setOpenJobId((cur) => (cur === jobId ? null : cur));
      setEvalCache((m) => {
        const n = { ...m };
        delete n[jobId];
        return n;
      });
      await refresh();
    } catch (e: any) {
      toastErr("发布失败", e.message);
      throw e;
    }
  }

  const [rejectTarget, setRejectTarget] = useState<Candidate | null>(null);
  async function rejectCandidate(target: Candidate, feedback: CandidateRejection) {
    const jobId = target.job_id;
    const result = await api<{ feedback?: CandidateFeedback }>(
      `/api/skill-candidates/${encodeURIComponent(jobId)}/reject`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...feedback, candidate_revision: target.candidate_revision }),
      },
    );
    if (result.feedback) handleFeedbackSaved(jobId, result.feedback);
    toastOk("已驳回候选");
    if (inDetail) {
      await loadCandidateDetail(jobId, true);
      return;
    }
    setOpenJobId((cur) => (cur === jobId ? null : cur));
    setEvalCache((m) => {
      const n = { ...m };
      delete n[jobId];
      return n;
    });
    await refresh();
  }
  const rejectDialog = rejectTarget && <CandidateRejectDialog key={rejectTarget.job_id}
    name={candidateName(rejectTarget)} onClose={() => setRejectTarget(null)}
    onReject={feedback => rejectCandidate(rejectTarget, feedback)} />;

  const showPublications = scope === "published";
  const isHistory = scope !== "open";
  const evaluated = cands.filter((c) => {
    const ev = recordedCandidateEvaluation(evalCache[c.job_id] || c.evaluation);
    return ev && ev.status !== "blocked" && c.review_status !== "validating";
  }).length;
  const recommended = cands.filter((c) => (evalCache[c.job_id] || c.evaluation)?.recommended_publish).length;
  const risky = cands.filter((c) => {
    const ev = recordedCandidateEvaluation(evalCache[c.job_id] || c.evaluation);
    return ev && ev.status !== "blocked" && c.review_status !== "validating" && !ev.recommended_publish;
  }).length;
  const published = cands.filter((c) => candidateReviewStatus(c) === "published").length;
  const rejected = cands.filter((c) => candidateReviewStatus(c) === "rejected").length;
  const openCand = openJobId ? cands.find((c) => c.job_id === openJobId) ?? candDetailRef.current[openJobId] ?? null : null;
  const detail = <CandidateModal
    onFeedbackSaved={handleFeedbackSaved}
    jobId={openJobId}
    cand={openCand}
    ev={openJobId ? evalCache[openJobId] ?? openCand?.evaluation ?? null : null}
    evaluating={openJobId ? !!evaluating[openJobId] : false}
    detailLoading={openJobId ? !!detailLoading[openJobId] : false}
    detailError={openJobId ? detailErrors[openJobId] || "" : ""}
    onRetryDetail={() => openJobId && void loadCandidateDetail(openJobId)}
    open={!!openJobId}
    presentation={inDetail ? "page" : "dialog"}
    backLabel={showPublications ? "返回发布历史" : "返回候选"}
    readOnly={isProcessedCandidate(openCand) || !canManage}
    onClose={() => onSelectCandidate ? onSelectCandidate(undefined, scope) : setOpenJobId(null)}
    onEvaluate={(force, method) => {
      if (!openJobId || isProcessedCandidate(openCand) || !canManage) return;
      void evaluate(openJobId, force, method);
    }}
    onUpdated={handleCandidateUpdated}
    onPublish={async (mode, revision, reason) => { if (openJobId) await validate(openJobId, mode, revision, reason); }}
    onReject={inDetail && openCand ? async () => { setRejectTarget(openCand); } : undefined}
  />;
  if (inDetail) return <>{detail}{rejectDialog}</>;

  return (
    <div className="workspace-page candidate-review-page">
      <WorkspaceHero icon={ClipboardCheck} tone={showPublications ? "sage" : "honey"} label="SKILL EVOLUTION"
        title={showPublications ? "发布历史" : "候选"} description={showPublications
          ? "按实际发布时间查看经 TE 候选发布的正式版本。" : "打开一条候选，查看来源、改动、验证和发布结果。"}
        actions={<Button variant="outline" size="sm" onClick={refresh} disabled={loading}>
          <RefreshCw aria-hidden="true" className="size-4" />刷新
        </Button>} />
      <div className="workspace-tools">
        {!showPublications && <div className="workspace-switch" role="group" aria-label="候选状态">
          <button type="button" aria-pressed={scope === "open"} onClick={() => { if (scope !== "open") { setPage(1); setCands([]); setScope("open"); } }}>待处理</button>
          <button type="button" aria-pressed={scope === "processed"} onClick={() => { if (scope !== "processed") { setPage(1); setCands([]); setScope("processed"); } }}>已处理/历史</button>
        </div>}
        {!showPublications && onOpenHistory && <Button variant="ghost" size="sm" onClick={onOpenHistory}>候选回放记录<ArrowUpRight size={14} aria-hidden="true" /></Button>}
      </div>
      {!showPublications && canManage && <SkillConsolidation onReady={id => {
        setScope("open"); setPage(1);
        if (onSelectCandidate) onSelectCandidate(id, "open"); else openCandidate(id);
      }} />}
      {!showPublications && <WorkspaceMetrics label="候选评审统计" items={[
        { label: isHistory ? "历史候选" : "待处理候选", value: total, Icon: FileDiff },
        { label: isHistory ? "已发布" : "已完成评估", value: isHistory ? published : evaluated, Icon: FlaskConical },
        { label: isHistory ? "已驳回" : "可采纳", value: isHistory ? rejected : recommended, Icon: CheckCircle2 },
        { label: isHistory ? "带验证证据" : "待改善或证据不足", value: isHistory ? evaluated : risky, Icon: ClipboardCheck },
      ].map(item => ({ ...item, value: (loading || listError) && !cands.length ? "—" : item.value }))} />}

      <Panel title={showPublications ? "已发布版本" : isHistory ? "已处理/历史候选" : "评审队列"} count={listError && !cands.length ? "—" : `${total} 个`}>
        {listError && <p className="p-3 text-sm text-destructive" role="alert">{listError}</p>}
        {!cands.length ? (
          !listError && <Empty>{loading ? "正在读取候选…" : showPublications ? "暂无发布记录。" : isHistory ? "暂无已处理候选。" : "暂无待发布候选。"}</Empty>
        ) : (
          <>
            <ul className="candidate-review-grid">
                {cands.map((c) => {
                  const ev = recordedCandidateEvaluation(evalCache[c.job_id] || c.evaluation);
                  const busy = !!evaluating[c.job_id] || c.review_status === "validating";
                  const processed = isProcessedCandidate(c);
                  const staticValidation = recordedStaticValidation(ev?.static_validation, c.static_validation);
                  const issue = replayIssue(ev);
                  const decisionReason = c.decision_reason || c.decision?.reason || "";
                  const decidedAt = shortTime(c.decided_at || c.decision?.decided_at);
                  return (
                    <li key={c.job_id} className="candidate-review-card">
                      <header>
                        <span className="workspace-icon workspace-honey"><FileDiff size={16} aria-hidden="true" /></span>
                        <div className="min-w-0">
                          <button type="button" className="candidate-card-title" onClick={() => openCandidate(c.job_id)}>{candidateName(c)}</button>
                          <p className="workspace-caption">{candidateBaseline(c)}</p>
                        </div>
                        <div className="candidate-card-status">{showPublications && (c.published_version ?? c.decision?.version) != null
                          ? <Pill tone="green">v{c.published_version ?? c.decision?.version}</Pill> : candidateStatusBadge(c)}</div>
                      </header>
                      <p className="candidate-card-rationale" title={c.rationale || c.job_id}>
                        <EntityReferences text={c.rationale || c.job_id} connectionId={c.baseline?.connection_id} />
                      </p>
                      <div className="candidate-card-meta">
                        {c.proposed_action && <Pill tone="blue">{c.proposed_action}</Pill>}
                        {candidateExperiencePaths(c).length > 0 && <Pill tone="blue">经验 Markdown</Pill>}
                        {!!c.bundle_diff?.changed_count && <Pill tone="blue">变更 {c.bundle_diff.changed_count} 个文件</Pill>}
                      </div>
                      <div className="candidate-card-evidence">
                        <div className="flex flex-col items-start gap-1">
                          {c.operation_error && <Pill tone="red">
                            {c.operation_error.phase === "publish" ? "发布失败" : "评估任务失败"}
                          </Pill>}
                          {decidedAt && <span className="text-[11px] text-muted-foreground">{decidedAt}</span>}
                          {decisionReason && (
                            <span className="max-w-[220px] truncate text-[11px] text-muted-foreground" title={decisionReason}>
                              {decisionReason}
                            </span>
                          )}
                        </div>
                        {c.publication ? <PublicationRecord record={c.publication} /> : <div className="flex flex-wrap gap-1.5">
                        {busy ? (
                          <Pill tone="amber">
                            {c.publication_pending ? "发布中…" : `评估中${c.replay_progress ? ` ${c.replay_progress.completed}/${c.replay_progress.total}` : "…"}`}
                          </Pill>
                        ) : ev ? <Pill tone={issue ? "amber" : "blue"}>
                          {ev.status === "blocked" ? "评估受阻" : issue
                            ? ev.replay?.validation_method === "candidate_execution" ? "候选执行失败" : "回放失败"
                            : "评估结束"}
                        </Pill> : <Pill tone="gray">{processed ? "未记录候选验证" : "待评估"}</Pill>}
                        <Pill tone={staticValidation ? staticValidation.passed ? "green" : "red" : "gray"}>
                          {staticValidation ? `静态检查${staticValidation.passed ? "通过" : "失败"}` : "未记录静态检查"}
                        </Pill>
                        {!busy && issue && <div className="mt-1 max-w-[220px] truncate text-[11px] text-destructive" title={issue}>{issue}</div>}
                        {!busy && ev && verificationResult(ev)}
                        </div>}
                      </div>
                      {!onSelectCandidate && <div className="candidate-card-feedback">
                        <CandidateFeedbackControls
                          jobId={c.job_id}
                          feedback={c.feedback}
                          readOnly={processed || !canManage}
                          onSaved={handleFeedbackSaved}
                        />
                      </div>}
                        <footer className="candidate-card-actions">
                          {onSelectCandidate || processed || !canManage ? (
                            <Button variant="outline" size="sm" onClick={() => openCandidate(c.job_id)}>
                              {busy ? "查看进度" : "查看详情"}
                            </Button>
                          ) : (
                            <>
                              <Button variant="outline" size="sm" disabled={busy || Boolean(c.replay_blockers?.length)} onClick={() => evaluate(c.job_id, true)}>
                                {busy ? "评估中…" : "重新评估"}
                              </Button>
                              <Button size="sm" onClick={() => openCandidate(c.job_id)}>查看回放并发布</Button>
                              {!busy && <ReplayBlockerNotice blockers={c.replay_blockers} />}
                              <Button disabled={busy} variant="ghost" className="text-destructive" size="sm" onClick={() => setRejectTarget(c)}>驳回</Button>
                            </>
                          )}
                        </footer>
                    </li>
                  );
                })}
            </ul>
            <PaginationControls page={page} totalPages={Math.ceil(total / PAGE_SIZE)} total={total}
              start={(page - 1) * PAGE_SIZE} end={(page - 1) * PAGE_SIZE + cands.length} onPageChange={setPage} />
          </>
        )}
      </Panel>

      {!onSelectCandidate && detail}
      {rejectDialog}
    </div>
  );
}
