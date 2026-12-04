import { api,getSkillConnectionId,setSkillConnectionId,tenantHeaders } from "@/api/client";
import {
Dot,
Empty,
ListViewport,
PaginationControls,
Panel,
Pill,
StatCard,
usePagedItems,
} from "@/components/common";
import { Button } from "@/components/ui/button";
import { clearEntityReference, readEntityReference } from "@/components/EntityReferences";
import { type StorageStatus } from "@/features/operations/api/client";
import { type EvalResult } from "@/features/replay/api/client";
import DatasetSelectionDialog,{ type DatasetSelection } from "@/features/replay/datasets/DatasetSelectionDialog";
import { type PageResponse } from "@/features/sessions/api/client";
import SessionFiltersBar from "@/features/sessions/components/SessionFilters";
import SessionTable from "@/features/sessions/components/SessionTable";
import { useSessionList,type SessionListFilters } from "@/features/sessions/hooks/useSessionList";
import { hydrateCandidates,mergeCandidateFeedback,type Candidate,type CandidateFeedback,type SkillListResp,type StatusResp } from "@/features/skills/api/client";
import { runSkillCommand } from "@/features/skills/api/skillJobs";
import { candidateBaseline } from "@/features/skills/provenance";
import { bindingStatus } from "@/features/skills/bindingStatus";
import CandidateModal from "@/features/skills/dashboard/CandidateModal";
import SessionModal,{ type SessTab } from "@/features/skills/dashboard/SessionModal";
import SetupChecklist from "@/features/skills/dashboard/SetupChecklist";
import SkillVersionModal from "@/features/skills/dashboard/SkillVersionModal";
import SkillEditModal from "@/features/skills/skills/SkillEditModal";
import { candidateExperiencePaths, EXPERIENCE_PREFIX } from "@/features/skills/experiencePaths";
import { toastErr,toastOk } from "@/lib/toast";
import { useCallback,useEffect,useRef,useState,type ReactNode } from "react";

const POLL_MS = 15_000;
const PAGE_SIZE = 20;

function mergeCandidateDetail(items: Candidate[], detail: Candidate): Candidate[] {
  const found = items.some((item) => item.job_id === detail.job_id);
  if (!found) return [detail, ...items];
  return items.map((item) => (
    item.job_id === detail.job_id ? { ...item, ...detail } : item
  ));
}

function serverPager(page: number, total: number, itemCount: number) {
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const currentPage = Math.min(Math.max(1, page), totalPages);
  const start = (currentPage - 1) * PAGE_SIZE;
  return {
    page: currentPage,
    totalPages,
    visiblePages: Math.min(10, totalPages),
    total,
    start,
    end: start + itemCount,
  };
}

export default function DashboardView({
  active,
  canManage = false,
  onNavigate,
}: {
  active: boolean;
  canManage?: boolean;
  /** Switch to another console view (used by the first-run setup checklist). */
  onNavigate: (view: string) => void;
}) {
  const [status, setStatus] = useState<StatusResp | null>(null);
  const [storage, setStorage] = useState<StorageStatus | null>(null);
  const [skillList, setSkillList] = useState<SkillListResp | null>(null);
  const [skillError, setSkillError] = useState("");
  const [maConnections, setMaConnections] = useState<{ connection_id: string; config?: { display_name?: string } }[]>([]);
  const [cloudConnection, setCloudConnection] = useState(
    getSkillConnectionId,
  );
  function chooseConnection(value: string) {
    if (value === cloudConnection) return;
    setSkillConnectionId(value);
    setCloudConnection(value);
    setSkillList(null);
    setSkillError("");
  }
  const currentConnection = useRef(cloudConnection);
  currentConnection.current = cloudConnection;
  useEffect(() => {
    const sync = () => {
      if (!active) return;
      const selected = getSkillConnectionId();
      if (selected === currentConnection.current) return;
      currentConnection.current = selected;
      setCloudConnection(selected);
      setSkillList(null);
      setSkillError("");
    };
    sync();
    window.addEventListener("console-skill-connection-changed", sync);
    return () => window.removeEventListener("console-skill-connection-changed", sync);
  }, [active]);
  const [cands, setCands] = useState<Candidate[]>([]);
  const [candidateTotal, setCandidateTotal] = useState(0);
  const [candidatePage, setCandidatePage] = useState(1);
  const [lastUpdate, setLastUpdate] = useState("—");
  // Session filters start from the URL (shareable/bookmarkable views) and are
  // written back on every change via history.replaceState.
  const FILTER_URL_KEYS = [
    "search",
    "status",
    "decision",
    "case",
    "skill",
    "start",
    "end",
    "sort_by",
    "order",
  ] as const;
  const readFiltersFromUrl = (): SessionListFilters => {
    const p = new URLSearchParams(window.location.search);
    const f: SessionListFilters = {};
    for (const k of FILTER_URL_KEYS) {
      const v = p.get(k);
      if (v) (f as Record<string, string>)[k] = v;
    }
    return f;
  };
  const [sessFilters, setSessFilters] = useState<SessionListFilters>(readFiltersFromUrl);
  const [selectedSessIds, setSelectedSessIds] = useState<string[]>([]);
  const [datasetSelection, setDatasetSelection] = useState<{ selection: DatasetSelection; count: number } | null>(null);
  const [exportFormat, setExportFormat] = useState<"csv" | "json">("csv");

  useEffect(() => {
    const p = new URLSearchParams(window.location.search);
    for (const k of FILTER_URL_KEYS) p.delete(k);
    for (const [k, v] of Object.entries(sessFilters)) {
      if (v) p.set(k, String(v));
    }
    const qs = p.toString();
    window.history.replaceState(null, "", qs ? `?${qs}` : window.location.pathname);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessFilters]);

  const sessions = useSessionList({
    filters: sessFilters,
    pageSize: PAGE_SIZE,
    pollMs: POLL_MS,
    enabled: active,
  });
  const [evalCache, setEvalCache] = useState<Record<string, EvalResult>>({});
  const [evaluating, setEvaluating] = useState<Record<string, boolean>>({});
  // Skill management modal: editName null=create, string=edit.
  const [skillEditName, setSkillEditName] = useState<string | null | undefined>(undefined);

  const inflight = useRef(false);
  const refreshSequence = useRef(0);
  const evaluatingRef = useRef<Record<string, boolean>>({});
  const evalCacheRef = useRef<Record<string, EvalResult>>({});
  // job_id -> last loaded full candidate detail; polled compact list items
  // are rehydrated from this so an open modal never loses its content.
  const candDetailRef = useRef<Record<string, Candidate>>({});
  evaluatingRef.current = evaluating;
  evalCacheRef.current = evalCache;

  // modal state
  const [skillModal, setSkillModal] = useState<{ name: string; version: number } | null>(null);
  const [sessModal, setSessModal] = useState<{ sid: string; tab: SessTab } | null>(() => {
    const sid = readEntityReference("session");
    return sid ? { sid, tab: "detail" } : null;
  });
  const [candJobId, setCandJobId] = useState<string | null>(null);
  const [detailLoading, setDetailLoading] = useState<Record<string, boolean>>({});
  const [detailErrors, setDetailErrors] = useState<Record<string, string>>({});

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
    setCandJobId(jobId);
    void loadCandidateDetail(jobId);
  }, [loadCandidateDetail]);

  const handleFeedbackSaved = useCallback((jobId: string, feedback: CandidateFeedback) => {
    candDetailRef.current[jobId] = mergeCandidateFeedback(candDetailRef.current[jobId] ?? { job_id: jobId }, feedback);
    setCands((items) => items.map((item) => item.job_id === jobId ? mergeCandidateFeedback(item, feedback) : item));
  }, []);

  const evaluate = useCallback(async (jobId: string, force: boolean, method: "auto" | "full_ab" = "auto") => {
    if (evaluatingRef.current[jobId]) return;
    setEvaluating((m) => ({ ...m, [jobId]: true }));
    try {
      const r = await runSkillCommand<EvalResult & { status?: string }>(
        `/api/skill-candidates/${encodeURIComponent(jobId)}/evaluate${force ? "?refresh=true" : ""}`,
        { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ validation_method: method }) }
      );
      if (r && r.status !== "not_found") {
        setEvalCache((m) => ({ ...m, [jobId]: r }));
      }
    } catch (e: any) {
      console.warn("evaluate failed", jobId, e.message);
    } finally {
      setEvaluating((m) => ({ ...m, [jobId]: false }));
    }
  }, []);

  // Batch export via the standalone /conversations/export endpoint.
  // "selected" exports checked sessions; "filtered" reuses the current
  // server-side filters so the export matches exactly what the list shows.
  const handleExport = useCallback(
    async (mode: "selected" | "filtered") => {
      const qs = new URLSearchParams();
      qs.set("format", exportFormat);
      if (mode === "selected") {
        if (!selectedSessIds.length) return;
        qs.set("ids", selectedSessIds.join(","));
      } else {
        for (const [k, v] of Object.entries(sessFilters)) {
          if (v && k !== "sort_by" && k !== "order") qs.set(k, String(v));
        }
      }
      const url = `/api/sessions/export?${qs.toString()}`;
      try {
        const res = await fetch(url, { headers: tenantHeaders(url) });
        if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
        const blob = await res.blob();
        const ext = exportFormat === "csv" ? "csv" : "json";
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `sessions_export.${ext}`;
        a.click();
        URL.revokeObjectURL(a.href);
        const count =
          Number(res.headers.get("X-Export-Count")) ||
          (mode === "selected" ? selectedSessIds.length : sessions.total);
        toastOk(`已导出 ${count} 个会话（${ext.toUpperCase()}）`);
      } catch (e: any) {
        toastErr("导出失败", e?.message || String(e));
      }
    },
    [exportFormat, selectedSessIds, sessFilters, sessions.total]
  );

  const refresh = useCallback(
    async (force: boolean) => {
      if (inflight.current && !force) return;
      const sequence = ++refreshSequence.current;
      inflight.current = true;
      const refreshFlag = force ? "&refresh=true" : "";
      const isCurrent = () => sequence === refreshSequence.current && cloudConnection === currentConnection.current;
      const apply = <T,>(request: Promise<T>, onValue: (value: T) => void, onError?: (error: Error) => void) =>
        request.then(value => {
          if (isCurrent()) onValue(value);
        }, error => {
          if (isCurrent()) onError?.(error);
        });
      await Promise.allSettled([
        apply(api<StatusResp>(`/status${force ? "?refresh=true" : ""}`), value => {
          setStatus(value);
          setLastUpdate("更新于 " + new Date().toLocaleTimeString("zh-CN", { hour12: false }));
        }),
        apply(api<StorageStatus>("/api/storage/status"), setStorage),
        apply(api<SkillListResp>("/api/skills", { headers: { "X-MA-Connection-Id": cloudConnection } }), value => {
          setSkillList(value);
          setSkillError("");
        }, error => setSkillError(error?.message || "Skill 列表请求失败")),
        apply(
          api<PageResponse<Candidate>>(
            `/api/skill-candidates?compact=true&limit=${PAGE_SIZE}&offset=${(candidatePage - 1) * PAGE_SIZE}${refreshFlag}`
          ),
          payload => {
            const nextCands = hydrateCandidates(payload.candidates || [], candDetailRef.current);
            const serverEvaluations: Record<string, EvalResult> = {};
            for (const c of nextCands) {
              if (c.evaluation) serverEvaluations[c.job_id] = c.evaluation;
            }
            const mergedCache = { ...evalCacheRef.current, ...serverEvaluations };
            if (Object.keys(serverEvaluations).length) {
              setEvalCache(m => ({ ...m, ...serverEvaluations }));
            }
            // Preserve the last good list when a refresh returns a transient empty response.
            setCands(current => nextCands.length || !current.length ? nextCands : current);
            if (payload.total != null) setCandidateTotal(payload.total);
            for (const c of nextCands) {
              if (!mergedCache[c.job_id] && !evaluatingRef.current[c.job_id]) {
                evaluate(c.job_id, false);
              }
            }
          },
        ),
        apply(api<{ connections: typeof maConnections }>("/api/ma/connections"),
          value => setMaConnections(value.connections || [])),
      ]);
      if (sequence === refreshSequence.current) inflight.current = false;
    },
    [candidatePage, evaluate, cloudConnection]
  );

  // poll
  useEffect(() => {
    if (!active) return;
    refresh(true);
    const id = setInterval(() => refresh(false), POLL_MS);
    return () => clearInterval(id);
  }, [active, refresh]);

  // ---- actions ---- //
  async function validate(jobId: string, mode: "auto" | "force", revision?: number) {
    if (!window.confirm("确认按当前审核结论发布该候选？")) return;
    try {
      const r = await runSkillCommand<{
        status?: string; version?: number; accepted?: boolean; reason?: string;
        evaluation?: EvalResult; feedback?: CandidateFeedback; deployment_status?: string;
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
      setCandidateTotal(total => Math.max(0, total - 1));
      toastOk("发布结果", (r.deployment_status === "bound" ? "已发布并挂载"
        : r.deployment_status === "unbound" ? "已发布，未挂载" : r.status || "done") + (r.version ? ` (v${r.version})` : ""));
      setEvalCache((m) => {
        const n = { ...m };
        delete n[jobId];
        return n;
      });
      if (candJobId === jobId) setCandJobId(null);
      await refresh(true);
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
      setEvalCache((m) => {
        const n = { ...m };
        delete n[jobId];
        return n;
      });
      if (candJobId === jobId) setCandJobId(null);
      toastOk("已驳回候选");
      refresh(true);
    } catch (e: any) {
      toastErr("驳回失败", e.message);
    }
  }

  const running = status?.running;
  const skills = Object.fromEntries(
    (skillList?.skills || []).map((skill) => [
      skill.connection_id ? `${skill.connection_id}:${skill.name}` : skill.name,
      skill,
    ])
  );
  const skillNames = Object.keys(skills);
  const openCand = candJobId ? cands.find((c) => c.job_id === candJobId) || null : null;
  const skillPager = usePagedItems(skillNames);
  const candPager = serverPager(candidatePage, candidateTotal, cands.length);
  const sessPager = serverPager(sessions.page, sessions.total, sessions.rows?.length || 0);

  return (
    <div className="mx-auto max-w-[1200px] px-[22px] py-[22px]">
      {/* header */}
      <div className="content-toolbar">
        <div className="flex items-center gap-2 text-[12px] font-[700] text-[#464c5e]">
          <Dot state={status ? (running ? "run" : "on") : "err"} />
          {status ? (running ? "进化任务运行中" : "进化服务空闲") : "进化服务不可达"}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <ConnBadge storage={storage} />
          <span className="text-xs text-muted-foreground">{lastUpdate}</span>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              refresh(true);
              sessions.reload();
            }}
          >
            刷新
          </Button>
        </div>
      </div>

      {/* stats */}
      <div className="mb-[18px] grid grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-3.5">
        <StatCard label="运行状态" value={status ? (running ? "进化中" : "空闲") : "不可达"} />
        <StatCard label="已入库会话" value={sessions.total} />
        <StatCard label="已注册技能" value={skillList?.skills.length ?? "—"} />
        <StatCard
          label="存储连接"
          value={storage ? (storage.reachable ? "正常" : "异常") : "—"}
        />
      </div>

      {/* first-run setup guidance (hidden once every step is done) */}
      <SetupChecklist active={active} onNavigate={onNavigate} />

      {datasetSelection && <DatasetSelectionDialog
        selection={datasetSelection.selection} selectionCount={datasetSelection.count}
        onClose={() => setDatasetSelection(null)}
        onSaved={() => { setDatasetSelection(null); onNavigate("datasets"); }}
      />}
      {/* sessions (unified list) */}
      <Panel
        title="会话"
        count={
          sessions.rows
            ? `${sessions.total} 条`
            : sessions.loading
              ? "加载中…"
              : sessions.error
                ? ""
                : "0 条"
        }
      >
        <SessionFiltersBar
          value={sessFilters}
          onApply={setSessFilters}
          skillOptions={sessions.skillCounts}
          actions={
            <div className="flex items-center gap-2">
              <Button variant="outline" size="sm" disabled={!selectedSessIds.length}
                onClick={() => setDatasetSelection({ selection: { session_ids: [...selectedSessIds] }, count: selectedSessIds.length })}>
                选中存为数据集
              </Button>
              <Button variant="outline" size="sm" disabled={!sessions.total}
                onClick={() => setDatasetSelection({ selection: { filters: { ...sessFilters } }, count: sessions.total })}>
                筛选存为数据集
              </Button>
              <select
                value={exportFormat}
                onChange={(e) => setExportFormat(e.target.value as "csv" | "json")}
                className="h-8 rounded-lg border border-border bg-background px-2 text-xs font-semibold outline-none"
                title="导出文件格式"
              >
                <option value="csv">CSV (Excel)</option>
                <option value="json">JSON</option>
              </select>
              <Button
                variant="outline"
                size="sm"
                disabled={!selectedSessIds.length}
                title={selectedSessIds.length ? "导出勾选的会话" : "先在列表中勾选会话"}
                onClick={() => handleExport("selected")}
              >
                导出选中 ({selectedSessIds.length})
              </Button>
              <Button
                variant="outline"
                size="sm"
                title={`按当前筛选条件批量导出，将导出 ${sessions.total} 条`}
                onClick={() => handleExport("filtered")}
              >
                导出筛选结果 ({sessions.total})
              </Button>
              {selectedSessIds.length > 0 && (
                <Button
                  variant="ghost"
                  size="sm"
                  title="清空勾选"
                  onClick={() => setSelectedSessIds([])}
                >
                  清空勾选
                </Button>
              )}
            </div>
          }
        />
        {sessions.stats && (
          <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border border-border bg-background/60 px-3 py-1.5 text-xs text-muted-foreground">
            <span>
              共 <span className="font-semibold text-foreground">{sessions.stats.total}</span> 条
            </span>
            <span>
              Good <span className="font-semibold text-green-600">{sessions.stats.good}</span> ·
              Bad <span className="font-semibold text-red-600">{sessions.stats.bad}</span>
            </span>
            <span>
              有价值 <span className="font-semibold text-foreground">{sessions.stats.valuable}</span>{" "}
              · 闲聊 <span className="font-semibold text-foreground">{sessions.stats.chitchat}</span>
            </span>
            <span>
              平均分{" "}
              <span className="font-mono font-semibold text-foreground">
                {sessions.stats.avg_score != null ? sessions.stats.avg_score.toFixed(2) : "—"}
              </span>
            </span>
          </div>
        )}
        <SessionTable
          rows={sessions.rows}
          emptyText={
            sessions.loading
              ? "会话加载中…（新租户首次加载可能需要数秒）"
              : sessions.error
                ? "会话列表暂不可用（自动重试中）：" + sessions.error
                : "暂无会话"
          }
          onOpen={(sid, tab) => setSessModal({ sid, tab })}
          selectedIds={selectedSessIds}
          onToggleSelect={(sid, checked) =>
            setSelectedSessIds((prev) =>
              checked ? [...new Set([...prev, sid])] : prev.filter((id) => id !== sid)
            )
          }
          onSelectAll={(checked) =>
            setSelectedSessIds((prev) => {
              const pageIds = (sessions.rows || [])
                .map((r) => r.session_id)
                .filter(Boolean) as string[];
              if (checked) {
                return [...new Set([...prev, ...pageIds])];
              }
              return prev.filter((id) => !pageIds.includes(id));
            })
          }
        />
        <PaginationControls {...sessPager} onPageChange={sessions.setPage} />
      </Panel>

      {/* candidates */}
      <Panel title="待发布候选" count={candidateTotal ? `${candidateTotal} 个` : ""}>
        {!cands.length ? (
          <Empty>暂无待发布候选</Empty>
        ) : (
          <>
            <ListViewport>
              <Table
                headers={[
                  "技能",
                  "动作",
                  "回放状态",
                  "客观结论",
                  "操作",
                ]}
              >
                {cands.map((c) => {
              const ev = evalCache[c.job_id] || c.evaluation;
              const busy = evaluating[c.job_id] || c.review_status === "validating";
              const verdict = ev?.replay?.verdict;
              const experiencePaths = candidateExperiencePaths(c);
              const open = () => openCandidate(c.job_id);
              return (
                <tr key={c.job_id}>
                  <td className="link border-b border-line px-4 py-2.5 align-top" onClick={open}>
                    {c.skill_name}
                    <div className="mt-1 text-xs text-muted-foreground">{candidateBaseline(c)}</div>
                    {experiencePaths.length > 0 && <div className="mt-1">
                      <Pill tone="blue">经验 Markdown · {experiencePaths.length}</Pill>
                      <div className="mt-1 break-all text-xs text-muted-foreground">
                        {experiencePaths.map(path => path.slice(EXPERIENCE_PREFIX.length)).join("、")}
                      </div>
                    </div>}
                  </td>
                  <Td>
                    <Pill tone="blue">{c.proposed_action || "-"}</Pill>
                  </Td>
                  <td className="link border-b border-line px-4 py-2.5 align-top" onClick={open}>
                    {busy ? (
                      <Pill tone="amber">
                        {c.publication_pending ? "发布中…" : `评估中${c.replay_progress ? ` ${c.replay_progress.completed}/${c.replay_progress.total}` : "…"}`}
                      </Pill>
                    ) : c.operation_error ? (
                      <Pill tone="red">{c.operation_error.phase === "publish" ? "发布失败" : "评估任务失败"}</Pill>
                    ) : ev ? (
                      <Pill tone={ev.replay?.error ? "amber" : "blue"}>
                        {ev.replay?.error
                          ? ev.replay.validation_method === "candidate_execution" ? "候选执行失败" : "回放失败"
                          : "评估结束"}
                      </Pill>
                    ) : (
                      <Pill tone="gray">待评估</Pill>
                    )}
                  </td>
                  <td className="link border-b border-line px-4 py-2.5 align-top" onClick={open}>
                    {!busy && ev ? (
                      ev.replay?.validation_method === "experience_review" ? (
                        <Pill tone="amber">历史结果 · 未回放</Pill>
                      ) : ev.replay?.validation_method === "experience_only" ? (
                        <Pill tone={ev.recommended_publish ? "green" : "red"}>{ev.recommended_publish ? "经验检查通过" : "经验检查未通过"}</Pill>
                      ) : ev.replay?.validation_method === "candidate_execution" ? (
                        <Pill tone="blue">候选执行验证 · 未对比</Pill>
                      ) : ev.replay?.ab_verdict === "accept" && (ev.replay?.ab_completed ?? 0) > 0 ? (
                        <Pill tone="green">指标改善</Pill>
                      ) : verdict === "inconclusive" ? (
                        <Pill tone="amber">无法确定</Pill>
                      ) : verdict === "reject" ? (
                        <Pill tone="red">未通过</Pill>
                      ) : (
                        <Pill tone="amber">未形成 A/B 结论</Pill>
                      )
                    ) : (
                      <span className="text-xs text-muted-foreground">—</span>
                    )}
                  </td>
                  <td className="border-b border-line px-4 py-2.5 align-top">
                    <div className="flex flex-wrap gap-1.5">
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={busy}
                        onClick={() => evaluate(c.job_id, true)}
                      >
                        重新评估
                      </Button>
                      <Button size="sm" disabled={busy} onClick={open}>
                        查看回放并发布
                      </Button>
                      <Button
                        variant="destructive"
                        size="sm"
                        onClick={() => rejectCandidate(c.job_id)}
                      >
                        驳回
                      </Button>
                    </div>
                  </td>
                </tr>
              );
                })}
              </Table>
            </ListViewport>
            <PaginationControls {...candPager} onPageChange={setCandidatePage} />
          </>
        )}
      </Panel>

      {/* skill versions */}
      <Panel
        title={
          <div className="flex w-full items-center justify-between">
            <span>
              技能版本{" "}
              <span className="text-xs font-normal text-muted-foreground">
                （点击行查看详情 / 切换版本）
              </span>
            </span>
            <div className="flex items-center gap-2">
              {maConnections.length > 1 && <select aria-label="MA Skill 连接"
                className="h-8 rounded-md border bg-background px-2 text-xs" value={cloudConnection}
                onChange={e => chooseConnection(e.target.value)}>
                <option value="">全部连接</option>
                {maConnections.map(c => <option key={c.connection_id} value={c.connection_id}>
                  {c.config?.display_name || c.connection_id}
                </option>)}
              </select>}
              <Button
                variant="outline"
                size="sm"
                onClick={() => setSkillEditName(null)}
              >
                + 新建技能
              </Button>
            </div>
          </div>
        }
        count={skillList ? `${skillNames.length} 个` : "—"}
      >
        {skillError && <div role="alert" className="flex items-center justify-between gap-3 p-4 text-sm text-destructive">
          <span>Skills 加载失败：{skillError}{skillList ? "；当前显示上次成功加载的数据。" : ""}</span>
          <Button variant="outline" size="sm" onClick={() => void refresh(true)}>重试加载 Skills</Button>
        </div>}
        {!skillList && !skillError ? <Empty>正在加载 Skills…</Empty>
        : !skillNames.length && !skillError ? (
          <Empty>注册表为空</Empty>
        ) : !!skillNames.length && (
          <>
            <ListViewport>
              <Table headers={["技能名", "Skill ID", "版本", "操作"]}>
                {skillPager.items.map((n) => {
                  const s = skills[n];
                  const name = s.name;
                  const select = () => {
                    if (s.connection_id) chooseConnection(s.connection_id);
                  };
                  const v = s.version || 0;
                  const canRoll = v > 1;
                  return (
                    <tr
                      key={n}
                      className="clickable"
                      onClick={() => { select(); setSkillModal({ name, version: v }); }}
                    >
                      <Td>{name}{s.connection_id && <span className="ml-2 text-xs text-muted-foreground">
                        {s.connection_id}
                      </span>}</Td>
                      <Td className="mono">{s.skill_id || "-"}</Td>
                      <Td>
                        <Pill tone="green">v{v}</Pill>
                        {s.connection_id && <span className="ml-2">
                          <Pill tone={bindingStatus(s).tone}>{bindingStatus(s).label}</Pill>
                        </span>}
                      </Td>
                      <td className="border-b border-line px-4 py-2.5 align-top">
                        <div className="flex items-center gap-2">
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={(e) => {
                              e.stopPropagation();
                              select(); setSkillEditName(name);
                            }}
                          >
                            编辑
                          </Button>
                          {canRoll ? (
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={(e) => {
                                e.stopPropagation();
                                select(); setSkillModal({ name, version: v });
                              }}
                            >
                              版本 / 回滚
                            </Button>
                          ) : (
                            <span className="text-xs text-muted-foreground">—</span>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </Table>
            </ListViewport>
            <PaginationControls {...skillPager} onPageChange={skillPager.setPage} />
          </>
        )}
      </Panel>

      {/* modals */}
      <SkillVersionModal
        name={skillModal?.name ?? null}
        initialVersion={skillModal?.version ?? null}
        open={!!skillModal}
        onClose={() => setSkillModal(null)}
        onRolled={() => refresh(true)}
      />
      <SkillEditModal
        name={skillEditName}
        open={skillEditName !== undefined}
        onClose={() => setSkillEditName(undefined)}
        onSaved={() => refresh(true)}
      />
      <SessionModal
        sid={sessModal?.sid ?? null}
        canDistill={canManage}
        initialTab={sessModal?.tab ?? "detail"}
        open={!!sessModal}
        onClose={() => { clearEntityReference("session"); setSessModal(null); }}
      />
      <CandidateModal
        onFeedbackSaved={handleFeedbackSaved}
        jobId={candJobId}
        cand={openCand}
        ev={candJobId ? evalCache[candJobId] ?? null : null}
        evaluating={candJobId ? !!evaluating[candJobId] : false}
        detailLoading={candJobId ? !!detailLoading[candJobId] : false}
        detailError={candJobId ? detailErrors[candJobId] || "" : ""}
        onRetryDetail={() => candJobId && void loadCandidateDetail(candJobId)}
        open={!!candJobId}
        readOnly={!canManage}
        showFeedback={false}
        onPublish={async (mode, revision) => { if (candJobId) await validate(candJobId, mode, revision); }}
        onClose={() => setCandJobId(null)}
        onEvaluate={(force, method) => candJobId && evaluate(candJobId, force, method)}
      />
    </div>
  );
}

// ---- Small helpers ---- //
function ConnBadge({ storage }: { storage: StorageStatus | null }) {
  if (!storage) {
    return (
      <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
        <Dot state="off" /> 存储：检查中
      </span>
    );
  }
  const ok = storage.reachable;
  const backend = storage.pg ? "PostgreSQL" : (storage.backend || "?").toUpperCase();
  const label = backend === "VIKING" ? "OpenViking" : backend;
  const title = [
    storage.endpoint ? "endpoint=" + storage.endpoint : "",
    storage.namespace ? "namespace=" + storage.namespace : "",
    "api_key=" + (storage.api_key_present ? "有" : "无"),
  ]
    .filter(Boolean)
    .join("\n");
  return (
    <span
      className="inline-flex items-center gap-1.5 text-xs text-muted-foreground"
      title={title}
    >
      <Dot state={ok ? "on" : "err"} /> {label}：
      {ok ? "已连接" : "不可达"}
    </span>
  );
}

function Table({
  headers,
  children,
}: {
  headers: string[];
  children: ReactNode;
}) {
  return (
    <table className="w-full border-collapse">
      <thead>
        <tr>
          {headers.map((h) => (
            <th
              key={h}
              className="border-b border-line px-4 py-2.5 text-left text-xs font-semibold text-muted-foreground"
            >
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>{children}</tbody>
    </table>
  );
}

function Td({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <td className={`border-b border-line px-4 py-2.5 align-top ${className || ""}`}>{children}</td>
  );
}
