import { api } from "@/api/client";
import { EntityReferences } from "@/components/EntityReferences";
import {
Empty,
ListViewport,
PaginationControls,
Panel,
Pill,
StatCard,
usePagedItems,
} from "@/components/common";
import { Button } from "@/components/ui/button";
import { type EvalResult } from "@/features/replay/api/client";
import { hydrateCandidates,mergeCandidateFeedback,type Candidate,type CandidateFeedback } from "@/features/skills/api/client";
import { runSkillCommand } from "@/features/skills/api/skillJobs";
import { candidateBaseline } from "@/features/skills/provenance";
import CandidateFeedbackControls from "@/features/skills/dashboard/CandidateFeedback";
import CandidateModal from "@/features/skills/dashboard/CandidateModal";
import { candidateExperiencePaths } from "@/features/skills/experiencePaths";
import { toastErr,toastOk } from "@/lib/toast";
import { useCallback,useEffect,useRef,useState,type ReactNode } from "react";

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

type CandidateScope = "open" | "processed";

function candidateReviewStatus(c: Candidate): string {
  return c.review_status || c.decision?.status || "open";
}

function isProcessedCandidate(c: Candidate | null): boolean {
  if (!c) return false;
  return candidateReviewStatus(c) !== "open";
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

function shortTime(value?: string): string {
  if (!value) return "";
  return value.slice(0, 19).replace("T", " ");
}

export default function CandidateReviewView({ active, canManage = false, initialCandidateId, initialScope = "open" }: {
  active: boolean;
  canManage?: boolean;
  initialCandidateId?: string;
  initialScope?: CandidateScope;
}) {
  const [cands, setCands] = useState<Candidate[]>([]);
  const [evalCache, setEvalCache] = useState<Record<string, EvalResult>>({});
  const [evaluating, setEvaluating] = useState<Record<string, boolean>>({});
  const [openJobId, setOpenJobId] = useState<string | null>(null);
  const [scope, setScope] = useState<CandidateScope>(initialScope);
  const [loading, setLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState<Record<string, boolean>>({});
  const [detailErrors, setDetailErrors] = useState<Record<string, string>>({});
  const evaluatingRef = useRef<Record<string, boolean>>({});
  const evalCacheRef = useRef<Record<string, EvalResult>>({});
  // job_id -> last loaded full candidate detail; polled list items are
  // rehydrated from this so an open modal never loses its content.
  const candDetailRef = useRef<Record<string, Candidate>>({});
  evaluatingRef.current = evaluating;
  evalCacheRef.current = evalCache;

  const loadCandidateDetail = useCallback(async (jobId: string) => {
    setDetailLoading(m => ({ ...m, [jobId]: true }));
    setDetailErrors(m => ({ ...m, [jobId]: "" }));
    try {
      const fetched = await api<Candidate>(
        `/api/skill-candidates/${encodeURIComponent(jobId)}/detail?include_replay=false`
      );
      const savedFeedback = candDetailRef.current[jobId]?.feedback;
      const detail = savedFeedback ? mergeCandidateFeedback(fetched, savedFeedback) : fetched;
      candDetailRef.current[jobId] = detail;
      setCands((items) => mergeCandidateDetail(items, detail));
      if (detail.evaluation) {
        setEvalCache((m) => ({ ...m, [jobId]: detail.evaluation as EvalResult }));
      }
      return detail;
    } catch (e: any) {
      setDetailErrors(m => ({ ...m, [jobId]: e.message || "详情请求失败" }));
      toastErr("加载评估详情失败", e.message);
      return null;
    } finally {
      setDetailLoading(m => ({ ...m, [jobId]: false }));
    }
  }, []);

  const openCandidate = useCallback((jobId: string) => {
    setOpenJobId(jobId);
    void loadCandidateDetail(jobId);
  }, [loadCandidateDetail]);

  useEffect(() => {
    if (initialCandidateId) openCandidate(initialCandidateId);
  }, [initialCandidateId, openCandidate]);

  // After an in-modal edit the backend bumps the candidate revision and drops
  // the cached evaluation, so clear the local cache and adopt the fresh detail.
  const handleCandidateUpdated = useCallback(async (detail: Candidate) => {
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
      setEvaluating((m) => ({ ...m, [jobId]: false }));
    }
  }, []);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const query = `?compact=true&scope=${scope}`;
      const data = await api<{ candidates: Candidate[] }>(`/api/skill-candidates${query}`);
      // Under load the backend may briefly fail to read the candidate store
      // and answer 200 with zero items; keep the on-screen list in that case.
      const raw = data.candidates || [];
      if (raw.length === 0 && cands.length > 0) {
        return;
      }
      const next = hydrateCandidates(raw, candDetailRef.current);
      const serverEvaluations: Record<string, EvalResult> = {};
      for (const c of next) {
        if (c.evaluation) serverEvaluations[c.job_id] = c.evaluation;
      }
      const mergedCache = { ...evalCacheRef.current, ...serverEvaluations };
      if (Object.keys(serverEvaluations).length) {
        setEvalCache((m) => ({ ...m, ...serverEvaluations }));
      }
      setCands(next);
      if (scope === "open" && canManage && !initialCandidateId) {
        for (const c of next) {
          if (!mergedCache[c.job_id] && !evaluatingRef.current[c.job_id]) {
            evaluate(c.job_id, false);
          }
        }
      }
    } catch (e: any) {
      toastErr("加载候选失败", e.message);
    } finally {
      setLoading(false);
    }
  }, [cands.length, evaluate, scope, canManage, initialCandidateId]);

  useEffect(() => {
    if (!active) return;
    void refresh();
    const timer = setInterval(() => void refresh(), 15_000);
    return () => clearInterval(timer);
  }, [active, refresh]);

  async function validate(jobId: string, mode: "auto" | "force", revision?: number) {
    if (!window.confirm("确认按当前审核结论发布该候选？")) return;
    try {
      const r = await runSkillCommand<{
        status?: string; version?: number; accepted?: boolean; reason?: string;
        evaluation?: EvalResult; feedback?: CandidateFeedback;
      }>(
        `/api/skill-candidates/${encodeURIComponent(jobId)}/validate`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ mode, ...(revision ? { candidate_revision: revision } : {}) }),
        }
      );
      if (r.accepted === false || ["stale", "rejected", "inconclusive", "blocked"].includes(r.status || "")) {
        throw new Error(r.reason || r.evaluation?.replay?.reason || `发布未完成：${r.status || "未通过发布门禁"}`);
      }
      if (r.feedback) handleFeedbackSaved(jobId, r.feedback);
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

  async function rejectCandidate(jobId: string) {
    if (!window.confirm("确认驳回该候选？候选与评估记录将保留在历史中。")) return;
    try {
      const result = await api<{ feedback?: CandidateFeedback }>(
        `/api/skill-candidates/${encodeURIComponent(jobId)}/reject`,
        { method: "POST" }
      );
      if (result.feedback) handleFeedbackSaved(jobId, result.feedback);
      toastOk("已驳回候选");
      setOpenJobId((cur) => (cur === jobId ? null : cur));
      setEvalCache((m) => {
        const n = { ...m };
        delete n[jobId];
        return n;
      });
      await refresh();
    } catch (e: any) {
      toastErr("驳回失败", e.message);
    }
  }

  const isHistory = scope === "processed";
  const evaluated = cands.filter((c) => {
    const ev = evalCache[c.job_id] || c.evaluation;
    return ev && ev.status !== "blocked" && c.review_status !== "validating";
  }).length;
  const recommended = cands.filter((c) => (evalCache[c.job_id] || c.evaluation)?.recommended_publish).length;
  const risky = cands.filter((c) => {
    const ev = evalCache[c.job_id] || c.evaluation;
    return ev && ev.status !== "blocked" && c.review_status !== "validating" && !ev.recommended_publish;
  }).length;
  const published = cands.filter((c) => candidateReviewStatus(c) === "published").length;
  const rejected = cands.filter((c) => candidateReviewStatus(c) === "rejected").length;
  const openCand = openJobId ? cands.find((c) => c.job_id === openJobId) ?? candDetailRef.current[openJobId] ?? null : null;
  const candPager = usePagedItems(cands);

  return (
    <div className="mx-auto max-w-[1200px] px-[22px] py-[22px]">
      <div className="content-toolbar">
        <div className="text-[12px] font-[700] text-[#464c5e]">
          {isHistory ? "正在查看已处理候选" : "正在查看待处理候选"}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant={scope === "open" ? "default" : "outline"}
            size="sm"
            onClick={() => setScope("open")}
          >
            待处理
          </Button>
          <Button
            variant={scope === "processed" ? "default" : "outline"}
            size="sm"
            onClick={() => setScope("processed")}
          >
            已处理/历史
          </Button>
          <Button variant="outline" size="sm" onClick={refresh} disabled={loading}>
            刷新
          </Button>
        </div>
      </div>

      <div className="mb-[18px] grid grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-3.5">
        <StatCard label={isHistory ? "历史候选" : "待评审候选"} value={cands.length} />
        <StatCard label={isHistory ? "已发布" : "已完成评估"} value={isHistory ? published : evaluated} />
        <StatCard label={isHistory ? "已驳回" : "可采纳"} value={isHistory ? rejected : recommended} />
        <StatCard label={isHistory ? "带验证证据" : "待改善或证据不足"} value={isHistory ? evaluated : risky} />
      </div>

      <Panel title={isHistory ? "已处理/历史候选" : "评审队列"} count={`${cands.length} 个`}>
        {!cands.length ? (
          <Empty>{isHistory ? "暂无已处理候选。" : "暂无待发布候选。"}</Empty>
        ) : (
          <>
            <ListViewport>
              <Table
                headers={[
                  "技能",
                  "动作",
                  "状态",
                  "回放状态",
                  "客观结论",
                  "用户标记",
                  "操作",
                ]}
              >
                {candPager.items.map((c) => {
                  const ev = evalCache[c.job_id] || c.evaluation;
                  const busy = !!evaluating[c.job_id] || c.review_status === "validating";
                  const verdict = ev?.replay?.verdict;
                  const processed = isProcessedCandidate(c);
                  const issue = replayIssue(ev);
                  const decisionReason = c.decision_reason || c.decision?.reason || "";
                  const decidedAt = shortTime(c.decided_at || c.decision?.decided_at);
                  return (
                    <tr key={c.job_id}>
                      <td className="link border-b border-line px-4 py-2.5 align-top" onClick={() => openCandidate(c.job_id)}>
                        <div className="font-semibold">{candidateName(c)}</div>
                        {candidateExperiencePaths(c).length > 0 && <Pill tone="blue">经验 Markdown</Pill>}
                        <div className="mt-1 text-xs text-muted-foreground">{candidateBaseline(c)}</div>
                        {(c.bundle_diff?.changed_count || 0) > 0 && (
                          <div className="mt-1">
                            <Pill tone="blue">变更 {c.bundle_diff?.changed_count} 个文件</Pill>
                          </div>
                        )}
                        <div className="mt-1 max-w-[320px] truncate text-xs text-muted-foreground" title={c.rationale || c.job_id}>
                          <EntityReferences text={c.rationale || c.job_id} connectionId={c.baseline?.connection_id} />
                        </div>
                      </td>
                      <Td><Pill tone="blue">{c.proposed_action || "-"}</Pill></Td>
                      <Td>
                        <div className="flex flex-col items-start gap-1">
                          {candidateStatusBadge(c)}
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
                      </Td>
                      <Td>
                        {busy ? (
                          <Pill tone="amber">
                            {c.publication_pending ? "发布中…" : `评估中${c.replay_progress ? ` ${c.replay_progress.completed}/${c.replay_progress.total}` : "…"}`}
                          </Pill>
                        ) : ev ? <Pill tone={issue ? "amber" : "blue"}>
                          {ev.status === "blocked" ? "评估受阻" : issue ? "回放失败" : "评估结束"}
                        </Pill> : <Pill tone="gray">待评估</Pill>}
                        {(ev?.static_validation || c.static_validation) && (
                          <div className="mt-1">
                            <Pill tone={(ev?.static_validation || c.static_validation)?.passed ? "green" : "red"}>
                              静态检查{(ev?.static_validation || c.static_validation)?.passed ? "通过" : "失败"}
                            </Pill>
                          </div>
                        )}
                        {!busy && issue && <div className="mt-1 max-w-[220px] truncate text-[11px] text-destructive" title={issue}>{issue}</div>}
                      </Td>
                      <Td>
                        {!busy && ev ? (
                          verdict === "accept" || ev.recommended_publish ? <Pill tone="green">验证通过</Pill>
                            : verdict === "inconclusive" ? <Pill tone="amber">无法确定</Pill>
                            : verdict === "reject" ? <Pill tone="red">未通过</Pill>
                            : <Pill tone="amber">无法确定</Pill>
                        ) : (
                          <span className="text-xs text-muted-foreground">—</span>
                        )}
                      </Td>
                      <Td>
                        <CandidateFeedbackControls
                          jobId={c.job_id}
                          feedback={c.feedback}
                          readOnly={processed || !canManage}
                          onSaved={handleFeedbackSaved}
                        />
                      </Td>
                      <Td>
                        <div className="flex flex-wrap gap-1.5">
                          {processed || !canManage ? (
                            <Button variant="outline" size="sm" onClick={() => openCandidate(c.job_id)}>
                              查看详情
                            </Button>
                          ) : (
                            <>
                              <Button variant="outline" size="sm" disabled={busy} onClick={() => evaluate(c.job_id, true)}>
                                {busy ? "评估中…" : "重新评估"}
                              </Button>
                              <Button size="sm" disabled={busy} onClick={() => openCandidate(c.job_id)}>查看回放并发布</Button>
                              <Button variant="destructive" size="sm" onClick={() => rejectCandidate(c.job_id)}>驳回</Button>
                            </>
                          )}
                        </div>
                      </Td>
                    </tr>
                  );
                })}
              </Table>
            </ListViewport>
            <PaginationControls {...candPager} onPageChange={candPager.setPage} />
          </>
        )}
      </Panel>

      <CandidateModal
        onFeedbackSaved={handleFeedbackSaved}
        jobId={openJobId}
        cand={openCand}
        ev={openJobId ? evalCache[openJobId] ?? openCand?.evaluation ?? null : null}
        evaluating={openJobId ? !!evaluating[openJobId] : false}
        detailLoading={openJobId ? !!detailLoading[openJobId] : false}
        detailError={openJobId ? detailErrors[openJobId] || "" : ""}
        onRetryDetail={() => openJobId && void loadCandidateDetail(openJobId)}
        open={!!openJobId}
        readOnly={isProcessedCandidate(openCand) || !canManage}
        onClose={() => setOpenJobId(null)}
        onEvaluate={(force, method) => {
          if (!openJobId || isProcessedCandidate(openCand)) return;
          evaluate(openJobId, force, method);
        }}
        onUpdated={handleCandidateUpdated}
        onPublish={async (mode, revision) => { if (openJobId) await validate(openJobId, mode, revision); }}
      />
    </div>
  );
}

function Table({ headers, children }: { headers: string[]; children: ReactNode }) {
  return (
    <table className="w-full border-collapse">
      <thead>
        <tr>
          {headers.map((h) => (
            <th key={h} className="border-b border-line px-4 py-2.5 text-left text-xs font-semibold text-muted-foreground">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>{children}</tbody>
    </table>
  );
}

function Td({ children }: { children: ReactNode }) {
  return <td className="border-b border-line px-4 py-2.5 align-top">{children}</td>;
}
