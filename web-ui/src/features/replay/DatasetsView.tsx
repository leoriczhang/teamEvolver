import { Empty,Pill } from "@/components/common";
import { WorkspaceHero, WorkspacePanelHeading } from "@/components/WorkspaceSections";
import { Button } from "@/components/ui/button";
import { Dialog,DialogContent,DialogDescription,DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
api,datasetPath,datasetPurpose,downloadDataset,isActiveRun,jsonBody,listDatasetDirectory,
type DatasetCase,type DatasetDetail,type DatasetPurpose,type DatasetRun,type SessionDataset,
} from "@/features/replay/api/datasets";
import DatasetSelectionDialog from "@/features/replay/datasets/DatasetSelectionDialog";
import ReplayRunView from "@/features/replay/ReplayRunView";
import { fmtTime } from "@/lib/format";
import { toastErr,toastOk } from "@/lib/toast";
import { ArrowLeft,ChevronRight,Database,Download,Eye,Pencil,Plus,RefreshCw,Repeat2,Search,Square,Trash2 } from "lucide-react";
import { useEffect,useRef,useState,type ReactNode } from "react";

const SIZE = 20;
const PURPOSES = [
  ["candidate_source", "候选来源数据集"],
  ["historical_regression", "历史回归数据集"],
] as const;
const SOURCE_MISSING: Record<string, string> = {
  source_archive_unavailable: "来源会话归档不可用",
  original_attachments_unavailable: "缺少可核验的原始附件",
  requires_materials: "原始材料或共享工作区输入无法核实",
  no_self_contained_task: "原会话不能独立执行，或证据不足",
  source_or_checklist_unverified: "原会话或验收项引用未通过核验",
  source_checklist_coverage_missing: "没有同时覆盖原始需求与候选进化点的可评估验收项",
  source_preparation_unavailable: "本次未能完成用例准备",
  duplicate_source_input: "与本组另一条来源使用同一任务和素材，已合并计数",
  historical_regression_overlap: "与历史回归使用同一原题，本次只执行一次",
  material_arrived_after_task: "原始附件在后续轮次出现，当前首轮回放不能原样还原",
};
const th = "border-b border-line bg-muted/40 px-4 py-3 text-left text-xs font-semibold text-muted-foreground whitespace-nowrap";
const td = "border-b border-line px-4 py-3 align-top text-sm";

function Pager({ page, total, onChange }: { page: number; total: number; onChange: (page: number) => void }) {
  return <div className="flex items-center justify-end gap-3 px-4 py-3 text-xs text-muted-foreground">
    <span>共 {total} 条 · {page} / {Math.max(1, Math.ceil(total / SIZE))} 页</span>
    <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => onChange(page - 1)}>上一页</Button>
    <Button size="sm" variant="outline" disabled={page * SIZE >= total} onClick={() => onChange(page + 1)}>下一页</Button>
  </div>;
}
function Status({ status }: { status: string }) {
  const labels: Record<string, string> = {
    queued: "排队中", running: "运行中", cancelling: "停止中", cancelled: "已停止", interrupted: "已中断",
    completed: "完成", succeeded: "完成", failed: "执行失败", skipped: "未执行", assessment_pending: "证据不足",
  };
  return <Pill tone={["completed", "succeeded"].includes(status) ? "green" : status === "failed" ? "red" : isActiveRun(status) ? "blue" : "gray"}>{labels[status] || status}</Pill>;
}
function Box({ children }: { children: ReactNode }) {
  return <section className="overflow-hidden rounded-xl border border-border bg-surface">{children}</section>;
}
function SearchBox({ value, onChange, placeholder }: { value: string; onChange: (text: string) => void; placeholder: string }) {
  return <div className="relative w-full max-w-[480px]"><Search className="absolute left-3 top-2.5 size-4 text-muted-foreground" />
    <Input className="pl-9" aria-label={placeholder} value={value} onChange={e => onChange(e.target.value)} placeholder={placeholder} /></div>;
}
function useDebounced(value: string) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => { const timer = setTimeout(() => setDebounced(value), 250); return () => clearTimeout(timer); }, [value]);
  return debounced;
}

function useDirectory(purpose: DatasetPurpose, active: boolean, tick: number) {
  const [datasets, setDatasets] = useState<SessionDataset[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState("");
  const debounced = useDebounced(search);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [incomplete, setIncomplete] = useState(false);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    setLoading(true);
    listDatasetDirectory(purpose, debounced, SIZE, (page - 1) * SIZE, controller.signal)
      .then(data => { if (!controller.signal.aborted) { setDatasets(data.datasets); setTotal(data.total); setIncomplete(!!data.incomplete); setError(""); if (page > 1 && !data.datasets.length) setPage(page - 1); } })
      .catch(e => { if (!controller.signal.aborted) setError(e.message); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [active, debounced, page, tick, purpose]);
  return { datasets, total, page, search, loading, error, incomplete, setPage,
    changeSearch: (value: string) => { setSearch(value); setPage(1); } };
}

export default function DatasetsView({ active }: { active: boolean }) {
  const [replayId, setReplayId] = useState(() => new URLSearchParams(window.location.search).get("replay") || "");
  const [datasetId, setDatasetId] = useState(() => new URLSearchParams(window.location.search).get("dataset") || "");
  const [showFirst, setShowFirst] = useState(() => !new URLSearchParams(window.location.search).has("dataset"));
  const [purpose, setPurpose] = useState<DatasetPurpose>(() =>
    new URLSearchParams(window.location.search).get("dataset_purpose") === "candidate_source"
      ? "candidate_source" : "historical_regression");
  const [tick, setTick] = useState(0);
  const candidate = useDirectory("candidate_source", active && !replayId, tick);
  const historical = useDirectory("historical_regression", active && !replayId, tick);
  const directories = { candidate_source: candidate, historical_regression: historical };
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<SessionDataset | null>(null);
  const [busy, setBusy] = useState("");
  const detailRef = useRef<HTMLDivElement>(null);
  const preferred = directories[purpose];
  const first = preferred.datasets[0] || (!preferred.loading
    ? (purpose === "candidate_source" ? historical : candidate).datasets[0] : undefined);
  const selected = datasetId || (showFirst ? first?.dataset_id : "") || "";
  const loading = candidate.loading || historical.loading;

  function openDataset(id: string, next: DatasetPurpose) {
    setDatasetId(id); setPurpose(next);
    if (window.innerWidth <= 760) window.requestAnimationFrame(() => detailRef.current?.scrollIntoView?.({ block: "start" }));
  }

  useEffect(() => {
    if (!active) return;
    const url = new URL(window.location.href);
    url.searchParams.set("view", "datasets");
    url.searchParams.set("dataset_purpose", purpose);
    if (datasetId) url.searchParams.set("dataset", datasetId); else url.searchParams.delete("dataset");
    window.history.replaceState(null, "", url.toString());
  }, [active, datasetId, purpose]);

  async function remove(dataset: SessionDataset) {
    if (!window.confirm(`删除数据集「${dataset.name}」及其重回放记录？来源 Session 会保留。`)) return;
    setBusy(dataset.dataset_id);
    try {
      await api(datasetPath(dataset.dataset_id), { method: "DELETE" });
      if (datasetId === dataset.dataset_id) setDatasetId("");
      toastOk("数据集已删除"); setTick(t => t + 1);
    }
    catch (e: any) { toastErr("删除失败", e.message); }
    finally { setBusy(""); }
  }
  async function download(dataset: SessionDataset) {
    setBusy(dataset.dataset_id);
    try { await downloadDataset(dataset); toastOk("数据集 ZIP 已导出"); }
    catch (e: any) { toastErr("导出失败", e.message); }
    finally { setBusy(""); }
  }

  if (replayId) return <ReplayRunView key={replayId} runId={replayId} active={active} onBack={() => {
    const url = new URL(window.location.href);
    url.searchParams.delete("replay");
    window.history.replaceState(null, "", url.toString());
    setReplayId("");
  }} />;
  return <div className="workspace-page dataset-page">
    <WorkspaceHero icon={Database} tone="sage" label="REPLAY COLLECTIONS" title="可重复验证的用例"
      description="用候选来源验证这次改动，用历史回归检查已有能力。"
      actions={<>
        <Button size="sm" variant="outline" onClick={() => setTick(t => t + 1)} disabled={loading}><RefreshCw className="size-4" />刷新</Button>
        <Button size="sm" onClick={() => setCreating(true)}><Plus className="size-4" />从会话创建</Button>
      </>} />
    <div className="workspace-library">
      <aside className="workspace-panel workspace-directory" aria-label="数据集目录">
        {PURPOSES.map(([key, label]) => {
          const { datasets, total, page, search, loading, error, incomplete, setPage, changeSearch } = directories[key];
          return <section key={key} aria-label={label} className="dataset-directory-group">
        <WorkspacePanelHeading title={label} actions={<span className="workspace-caption">{error || loading ? "—" : `${total} 个`}</span>} />
        <div className="workspace-directory-search"><SearchBox value={search}
          onChange={changeSearch} placeholder={`搜索${label}`} /></div>
        {error && <p role="alert" className="workspace-directory-notice text-destructive">{error}</p>}
        {incomplete && <p role="status" className="workspace-directory-notice">当前只显示已确认用途的数据集，可搜索名称继续查找。</p>}
        <ul className="workspace-directory-list">
          {datasets.map(dataset => <li key={dataset.dataset_id} className="dataset-directory-entry">
            <button type="button" className="workspace-directory-item" aria-label={dataset.name}
              aria-pressed={selected === dataset.dataset_id} onClick={() => openDataset(dataset.dataset_id, key)}>
              <span className="workspace-icon workspace-sage"><Database size={16} aria-hidden="true" /></span>
              <span className="workspace-directory-copy"><strong>{dataset.name}</strong>
                <small>{dataset.case_count} 条用例{!!dataset.archived_case_count && ` · 归档 ${dataset.archived_case_count} 条`}
                  {dataset.source_kind === "candidate_source" && " · 自动生成"}</small></span>
              <ChevronRight size={14} aria-hidden="true" />
            </button>
            {!!dataset.description && <p className="dataset-directory-description">{dataset.description}</p>}
            <div className="dataset-directory-actions">
              {key === "historical_regression" && <Button variant="ghost" size="icon-sm"
                aria-label={`编辑 ${dataset.name}`} onClick={() => setEditing(dataset)}><Pencil className="size-4" /></Button>}
              <Button variant="ghost" size="icon-sm" aria-label={`导出 ${dataset.name}`} disabled={busy === dataset.dataset_id} onClick={() => download(dataset)}><Download className="size-4" /></Button>
              {key === "historical_regression" && <Button variant="ghost" size="icon-sm"
                className="text-destructive" aria-label={`删除 ${dataset.name}`} disabled={busy === dataset.dataset_id}
                onClick={() => remove(dataset)}><Trash2 className="size-4" /></Button>}
            </div>
          </li>)}
        </ul>
        {!datasets.length && <Empty>{loading ? "加载数据集中…" : error ? "数据集暂不可用，请重试"
          : incomplete ? "已确认用途的记录中没有匹配项。" : search ? "没有匹配的数据集"
          : key === "candidate_source" ? "暂无候选来源数据集。含真实来源的候选会在后台自动准备。"
            : "暂无历史回归数据集。从会话中创建可重复验证的集合。"}</Empty>}
        {total > SIZE && <Pager page={page} total={total} onChange={setPage} />}
          </section>;
        })}
      </aside>
      <div ref={detailRef} className="workspace-detail">
        {selected ? <DatasetContents key={selected} datasetId={selected} active={active} directoryRevision={tick}
          onPurposeResolved={datasetId ? setPurpose : undefined}
          onChanged={() => setTick(value => value + 1)}
          onBack={() => { setShowFirst(false); setDatasetId(""); }} />
          : <div className="workspace-panel workspace-placeholder">
            <Database aria-hidden="true" size={26} /><h2>数据集详情</h2>
            <p>{loading ? "正在加载数据集目录…" : "选择一个数据集，查看用例和历史回放。"}</p>
          </div>}
      </div>
    </div>
    {creating && <DatasetSelectionDialog onClose={() => setCreating(false)} onSaved={dataset => {
      setCreating(false); openDataset(dataset.dataset_id, "historical_regression"); setTick(t => t + 1);
    }} />}
    {editing && <MetadataDialog dataset={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); setTick(t => t + 1); }} />}
  </div>;
}

function DatasetContents({ datasetId, active, directoryRevision, onBack, onChanged, onPurposeResolved }: {
  datasetId: string; active: boolean; directoryRevision: number; onBack: () => void; onChanged: () => void;
  onPurposeResolved?: (purpose: DatasetPurpose) => void;
}) {
  const path = datasetPath(datasetId);
  const [data, setData] = useState<DatasetDetail | null>(null);
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState("");
  const debounced = useDebounced(search);
  const [tick, setTick] = useState(0);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState(false);
  const [running, setRunning] = useState(false);
  const [selectedCase, setSelectedCase] = useState<DatasetCase | null>(null);
  const [historicalItem, setHistoricalItem] = useState(false);
  const [downloadBusy, setDownloadBusy] = useState(false);
  const [busyCase, setBusyCase] = useState("");
  const [runs, setRuns] = useState<DatasetRun[]>([]);
  const [runListPage, setRunListPage] = useState(1);
  const [runTotal, setRunTotal] = useState<number | null>(null);
  const [runId, setRunId] = useState("");
  const [run, setRun] = useState<DatasetRun | null>(null);
  const [runPage, setRunPage] = useState(1);
  const [runError, setRunError] = useState("");
  const [runTick, setRunTick] = useState(0);
  const [result, setResult] = useState<Record<string, any> | null>(null);
  const [stopping, setStopping] = useState(false);
  const hasActive = runs.some(r => isActiveRun(r.status)) || !!run && isActiveRun(run.status);
  const datasetAvailable = !!data && !notFound;
  const generated = data?.source?.kind === "candidate_source";
  const candidateLink = data?.source?.candidate_id
    ? `?view=candidates&candidate=${encodeURIComponent(data.source.candidate_id)}`
    : "?view=candidates";
  const forReview = !!data && datasetPurpose(data) === "candidate_source";
  useEffect(() => {
    if (data) onPurposeResolved?.(datasetPurpose(data));
  }, [data, onPurposeResolved]);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    setLoading(true); setError(""); setNotFound(false);
    api<DatasetDetail>(`${path}?search=${encodeURIComponent(debounced)}&limit=${SIZE}&offset=${(page - 1) * SIZE}`, { signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) { setData(value); setError(""); if (page > 1 && !value.cases.length) setPage(page - 1); } })
      .catch(e => { if (!controller.signal.aborted) {
        setError(e.message);
        if (e.status === 404) {
          setNotFound(true); setData(null); setRuns([]); setRun(null); setRunId("");
        }
      } })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [active, path, page, debounced, tick, directoryRevision]);

  useEffect(() => {
    if (!active || !datasetAvailable || forReview) return;
    const controller = new AbortController();
    api<{ runs: DatasetRun[]; total: number }>(`${path}/runs?limit=${SIZE}&offset=${(runListPage - 1) * SIZE}`, { signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) {
        setRuns(value.runs); setRunTotal(value.total); setRunError("");
        setRunId(current => current || value.runs[0]?.run_id || "");
      } })
      .catch(e => { if (!controller.signal.aborted) setRunError(e.message); });
    return () => controller.abort();
  }, [active, datasetAvailable, forReview, path, runListPage, runTick]);
  useEffect(() => {
    if (!active || !datasetAvailable || !runId) return;
    const controller = new AbortController();
    api<DatasetRun>(`${path}/runs/${encodeURIComponent(runId)}?limit=${SIZE}&offset=${(runPage - 1) * SIZE}`, { signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) { setRun(value); setRunError(""); } })
      .catch(e => { if (!controller.signal.aborted) setRunError(e.message); });
    return () => controller.abort();
  }, [active, datasetAvailable, path, runId, runPage, runTick]);
  useEffect(() => {
    if (!active || !hasActive) return;
    const timer = setTimeout(() => setRunTick(t => t + 1), 3000);
    return () => clearTimeout(timer);
  }, [active, hasActive, runTick]);

  async function removeCase(row: DatasetCase) {
    if (!window.confirm("从数据集移除此条 Session？来源 Session 会保留。")) return;
    setBusyCase(row.case_id);
    try { await api(`${path}/cases/${row.case_id}`, jsonBody({ expected_revision: data?.revision }, "DELETE")); onChanged(); toastOk("Case 已移除"); }
    catch (e: any) { toastErr("移除失败", e.message); }
    finally { setBusyCase(""); }
  }
  async function openCase(caseId: string, historical = false) {
    setBusyCase(caseId);
    try {
      const sourcePath = historical ? `${path}/runs/${encodeURIComponent(runId)}` : path;
      const detail = await api<DatasetCase>(`${sourcePath}/cases/${encodeURIComponent(caseId)}`);
      setHistoricalItem(historical); setSelectedCase(detail);
    }
    catch (e: any) { toastErr("加载条目失败", e.message); }
    finally { setBusyCase(""); }
  }
  async function openResult(caseId: string) {
    setBusyCase(caseId);
    try { setResult(await api(`${path}/runs/${encodeURIComponent(runId)}/results/${encodeURIComponent(caseId)}`)); }
    catch (e: any) { toastErr("加载结果失败", e.message); }
    finally { setBusyCase(""); }
  }
  async function stop() {
    setStopping(true);
    try { await api(`${path}/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" }); setRunTick(t => t + 1); toastOk("已请求停止", "当前执行中的条目结束后停止后续执行"); }
    catch (e: any) { toastErr("停止失败", e.message); }
    finally { setStopping(false); }
  }
  async function download() {
    if (!data) return;
    setDownloadBusy(true);
    try { await downloadDataset(data); toastOk("数据集 ZIP 已导出"); }
    catch (e: any) { toastErr("导出失败", e.message); }
    finally { setDownloadBusy(false); }
  }
  if (!loading && !data && error) return <div className="dataset-detail-stack">
    <Box><div className="space-y-4 p-5">
      <h2 className="text-xl font-bold">{notFound ? "数据集不可用" : "数据集加载失败"}</h2>
      <p role="alert" className="text-sm text-muted-foreground">{notFound
        ? "该数据集不存在、已删除，或不属于当前租户。请返回列表查看当前租户的数据集。"
        : error}</p>
      <div className="flex gap-2">
        <Button variant="outline" onClick={onBack}><ArrowLeft className="size-4" />返回数据集列表</Button>
        <Button variant="outline" onClick={() => setTick(t => t + 1)}><RefreshCw className="size-4" />重试</Button>
      </div>
    </div></Box>
  </div>;
  return <div className="dataset-detail-stack">
    <section className="workspace-panel dataset-summary">
      <header className="dataset-detail-heading">
        <div className="workspace-kicker">{forReview ? "CANDIDATE SOURCE" : "REPLAY DATASET"} / {datasetId}</div>
        <h2>{data?.name || "正在读取数据集…"}</h2>
        {data?.description && <p>{data.description}</p>}
        {forReview && <div className="workspace-tags"><span>候选来源快照</span>{data?.source?.revision != null && <span>r{data.source.revision}</span>}</div>}
        <div className="dataset-actions">
          {forReview ? <Button size="sm" asChild><a href={candidateLink}>前往候选评审</a></Button>
            : <Button size="sm" disabled={!data?.case_count || hasActive}
                onClick={() => setRunning(true)}><Repeat2 className="size-4" />批量重回放</Button>}
          {!forReview && <Button size="sm" variant="outline" disabled={!data || hasActive}
            onClick={() => setAdding(true)}><Plus className="size-4" />添加 Session</Button>}
          <Button size="sm" variant="outline" disabled={!data || downloadBusy} onClick={download}><Download className="size-4" />{downloadBusy ? "导出中…" : "导出 ZIP"}</Button>
          {!forReview && <Button size="sm" variant="ghost" disabled={!data || hasActive}
            onClick={() => setEditing(true)}><Pencil className="size-4" />编辑</Button>}
        </div>
      </header>
      <dl className="dataset-facts">
        <div><dt>用例数量</dt><dd>{data ? `${data.case_count} 条` : "—"}</dd></div>
        {generated ? <div><dt>候选修订</dt><dd>{data.source?.revision != null ? `r${data.source.revision}` : "—"}</dd></div>
          : <div><dt>历史回放</dt><dd>{runTotal == null ? "—" : `${runTotal} 批`}</dd></div>}
        <div><dt>历史归档</dt><dd>{data ? `${data.archived_case_count ?? 0} 条` : "—"}</dd></div>
        <div><dt>创建时间</dt><dd>{fmtTime(data?.created_at)}</dd></div>
      </dl>
    </section>
    {!!data?.source?.superseded_by?.length && <details className="workspace-panel dataset-coverage" open>
      <summary>此批次已拆分，原修订和回放仍保留</summary>
      <ul>{data.source.superseded_by.map(id => <li key={id}>
        <a className="text-accent underline" href={`?view=datasets&dataset=${encodeURIComponent(id)}`}>{id}</a>
      </li>)}</ul>
    </details>}
    {!!data?.source?.linked_regressions?.length && <details className="workspace-panel dataset-coverage" open>
      <summary>复用历史原题 · {data.source.linked_regressions.length} 条</summary>
      <ul>{data.source.linked_regressions.map(item => <li key={`${item.dataset_id}:${item.case_id}`}>
        <a className="text-accent underline" href={`?view=datasets&dataset=${encodeURIComponent(item.dataset_id)}`}>
          {item.dataset_name}
        </a>{` · r${item.revision} · ${item.case_id}`}
      </li>)}</ul>
    </details>}
    {!!data?.source?.duplicate_sources?.length && <details className="workspace-panel dataset-coverage">
      <summary>重复来源 · {data.source.duplicate_sources.length} 条</summary>
      <ul>{data.source.duplicate_sources.map(item => <li key={item.source_case_id}>
        {item.native_session_id || item.source_case_id}{` · 归入 ${item.representative_case_id}`}
      </li>)}</ul>
    </details>}
    {!!data?.source?.missing?.length && <details className="workspace-panel dataset-coverage" open>
      <summary>未覆盖来源 · {data.source.missing.length}</summary>
      <ul>
        {data.source.missing.map((item, i) => <li key={item.session_id || i}>
          {SOURCE_MISSING[item.reason] || item.reason}{item.native_session_id && ` · ${item.native_session_id}`}
        </li>)}
      </ul>
    </details>}
    {error && <p role="alert" className="text-destructive">{error}<Button variant="ghost" size="sm" onClick={() => setTick(t => t + 1)}>重试</Button></p>}
    <Box>
      <div className="workspace-panel-heading dataset-case-heading">
        <h3>数据集用例</h3>
        <SearchBox value={search} onChange={value => { setSearch(value); setPage(1); }} placeholder="搜索 Trace ID、Session ID 或用户问题" />
      </div>
      <div className="overflow-auto"><table className="w-full min-w-[680px] border-collapse"><thead><tr>{["用例 / 用户问题", "来源 Trace / Session", "业务时间 / 拉取入库", "Skill", "操作"].map(text => <th key={text} className={th}>{text}</th>)}</tr></thead>
      <tbody>{data?.cases.map(row => <tr key={row.case_id}>
        <td className={td}><button className="line-clamp-2 max-w-[420px] text-left font-medium hover:text-accent" title={row.query} onClick={() => openCase(row.case_id)}>{row.query || row.metadata.title || "缺少 Query，请编辑补齐"}</button><span className="mt-1 block text-xs text-muted-foreground">{row.checks.length} 条 Checklist</span></td>
        <td className={td}><button className="block max-w-[180px] truncate font-mono text-xs text-accent" title={row.provenance.trace_id || row.provenance.session_id} onClick={() => openCase(row.case_id)}>{row.provenance.trace_id || row.provenance.session_id}</button><div className="mt-1 text-xs text-muted-foreground">{row.metadata.user_alias || "—"}</div></td>
        <td className={`${td} whitespace-nowrap text-xs`}><div>{fmtTime(row.provenance.timestamp)}</div><div className="mt-1 text-muted-foreground">拉取 {fmtTime(row.provenance.ingested_at)}</div></td>
        <td className={td}><div className="flex max-w-[200px] flex-wrap gap-1">{row.skill_ids.length ? row.skill_ids.map(skill => <Pill key={skill} tone="blue">{skill}</Pill>) : "—"}</div></td>
        <td className={td}><div className="flex gap-1"><Button variant="ghost" size="icon-sm" disabled={busyCase === row.case_id} aria-label={`查看 Case ${row.provenance.session_id}`} onClick={() => openCase(row.case_id)}><Eye className="size-4" /></Button>{!forReview && <Button variant="ghost" size="icon-sm" className="text-destructive" disabled={hasActive || busyCase === row.case_id} aria-label={`移除 Case ${row.provenance.session_id}`} onClick={() => removeCase(row)}><Trash2 className="size-4" /></Button>}</div></td>
      </tr>)}</tbody></table></div>
      {!data?.cases.length && <Empty>{!data ? "加载 Case 中…" : search ? "没有匹配的 Case"
        : forReview ? "本组无新增用例，请查看关联的历史原题和未覆盖来源。" : "数据集为空，可添加 Session"}</Empty>}
      <Pager page={page} total={data?.total || 0} onChange={setPage} />
    </Box>
    {!forReview && <Box>
      <div className="workspace-panel-heading dataset-history-heading"><h3>批量重回放验证</h3><Button variant="outline" size="sm" onClick={() => setRunTick(t => t + 1)}><RefreshCw className="size-3.5" />刷新</Button></div>
      {runError && <p role="alert" className="px-4 pt-3 text-sm text-destructive">{runError}</p>}
      {!runs.length && !run ? <Empty>{runError ? "回放记录暂时不可用。" : runTotal == null
        ? "正在读取回放记录…" : "暂无重回放记录。点击“批量重回放”开始验证。"}</Empty> : <>
        <div className="dataset-history-toolbar">
          <select className="h-9 max-w-[380px] rounded-lg border bg-background px-2 text-xs" aria-label="选择重回放批次" value={runId} onChange={e => { setRunId(e.target.value); setRunPage(1); setRun(null); }}>
            {runId && !runs.some(r => r.run_id === runId) && <option value={runId}>{runId}</option>}
            {runs.map(r => <option key={r.run_id} value={r.run_id}>{fmtTime(r.created_at)} · {r.run_id.slice(-8)}</option>)}
          </select>
          {run && <><Status status={run.status} /><span className="text-muted-foreground">进度 {run.completed}/{run.total} · 成功 {run.succeeded} · 失败 {run.failed}{!!run.unassessed && ` · 证据不足 ${run.unassessed}`} · 未执行 {run.skipped}</span>
            {run.finished_at && <span className="text-xs text-muted-foreground">结束于 {fmtTime(run.finished_at)}</span>}
            {isActiveRun(run.status) && <Button size="sm" variant="outline" disabled={stopping || run.status === "cancelling"} onClick={stop}><Square className="size-3" />停止</Button>}
          </>}
        </div>
        {runTotal != null && runTotal > SIZE && <Pager page={runListPage} total={runTotal} onChange={setRunListPage} />}
        {run?.error && <p className="px-4 pb-3 text-sm text-destructive">{run.error}</p>}
        {run && <><div className="mx-4 mb-3 h-1.5 overflow-hidden rounded bg-muted" role="progressbar" aria-label="重回放进度" aria-valuemin={0} aria-valuemax={run.total} aria-valuenow={run.completed}><div className="h-full bg-accent transition-all" style={{ width: `${100 * run.completed / Math.max(1, run.total)}%` }} /></div>
          <div className="overflow-auto"><table className="w-full min-w-[960px] border-collapse"><thead><tr>{["#", "用户问题", "执行状态", "是否成功", "重回放 Trace", "来源 Trace", "操作"].map(text => <th className={th} key={text}>{text}</th>)}</tr></thead>
            <tbody>{run.cases?.map((row, index) => <tr key={row.case_id}>
              <td className={td}>{(runPage - 1) * SIZE + index + 1}</td><td className={td}><p className="line-clamp-2 max-w-[480px]" title={row.query}>{row.query}</p>{row.error && <p className="mt-1 max-w-[480px] text-xs text-destructive">{row.error}</p>}</td>
              <td className={td}><Status status={row.status} /></td><td className={td}>{row.success == null ? <span className="text-muted-foreground">未判定</span> : <Pill tone={row.success ? "green" : "red"}>{row.success ? "成功" : "未通过"}</Pill>}</td>
              <td className={td}>{row.replay_trace_id ? <button className="max-w-[160px] truncate font-mono text-xs text-accent" title={row.replay_trace_id} onClick={() => openResult(row.case_id)}>{row.replay_trace_id}</button> : "—"}</td>
              <td className={td}><button className="max-w-[160px] truncate font-mono text-xs text-accent" title={row.trace_id || row.session_id} onClick={() => openCase(row.case_id, true)}>{row.trace_id || row.session_id}</button></td>
              <td className={td}><Button variant="ghost" size="sm" disabled={busyCase === row.case_id || !["completed", "failed", "skipped", "assessment_pending"].includes(row.status)} onClick={() => openResult(row.case_id)}>结果</Button></td>
            </tr>)}</tbody></table></div><Pager page={runPage} total={run.total} onChange={setRunPage} /></>}
      </>}
    </Box>}
    {adding && data && <DatasetSelectionDialog appendTo={data} onClose={() => setAdding(false)} onSaved={() => { setAdding(false); onChanged(); }} />}
    {editing && data && <MetadataDialog dataset={data} onClose={() => setEditing(false)} onSaved={() => { setEditing(false); onChanged(); }} />}
    {selectedCase && <CaseDialog datasetCase={selectedCase} revision={data?.revision} path={path} readOnly={forReview || hasActive || historicalItem} onClose={() => setSelectedCase(null)} onSaved={() => { setSelectedCase(null); setTick(t => t + 1); }} />}
    {running && <RunDialog path={path} count={data?.case_count || 0} onClose={() => setRunning(false)} onStarted={value => { setRunning(false); setRunId(value.run_id); setRunPage(1); setRunListPage(1); setRun(value); setRunTick(t => t + 1); }} />}
    {result && <ResultDialog result={result} onClose={() => setResult(null)} />}
  </div>;
}

function MetadataDialog({ dataset, onClose, onSaved }: { dataset: SessionDataset; onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState(dataset.name);
  const [description, setDescription] = useState(dataset.description);
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try { await api(datasetPath(dataset.dataset_id), jsonBody({ name, description, expected_revision: dataset.revision }, "PATCH")); toastOk("数据集已更新"); onSaved(); }
    catch (e: any) { toastErr("保存失败", e.message); }
    finally { setBusy(false); }
  }
  return <Dialog open onOpenChange={open => !open && !busy && onClose()}><DialogContent><DialogTitle>编辑数据集</DialogTitle><DialogDescription>修改名称和描述。</DialogDescription>
    <label className="space-y-2">名称<Input aria-label="数据集名称" value={name} maxLength={120} onChange={e => setName(e.target.value)} /></label>
    <label className="space-y-2">描述<Textarea aria-label="数据集描述" value={description} maxLength={2000} onChange={e => setDescription(e.target.value)} /></label>
    <div className="flex justify-end gap-2"><Button variant="outline" disabled={busy} onClick={onClose}>取消</Button><Button disabled={busy || !name.trim()} onClick={save}>{busy ? "保存中…" : "保存"}</Button></div>
  </DialogContent></Dialog>;
}
function CaseDialog({ datasetCase, revision, path, readOnly, onClose, onSaved }: { datasetCase: DatasetCase; revision?: number; path: string; readOnly: boolean; onClose: () => void; onSaved: () => void }) {
  const [query, setQuery] = useState(datasetCase.query);
  const [outputChecks, setOutputChecks] = useState(datasetCase.checks.filter(check => check.kind === "output").map(check => check.text).join("\n"));
  const [trajectoryChecks, setTrajectoryChecks] = useState(datasetCase.checks.filter(check => check.kind === "trajectory").map(check => check.text).join("\n"));
  const [busy, setBusy] = useState(false);
  const evidenceLabels = { text: "回复", artifact: "交付文件", image: "画面", video: "连续画面", audio: "音频", audio_video: "音画对照" };
  async function save() {
    setBusy(true);
    const output = outputChecks.split("\n").map(text => text.trim()).filter(Boolean);
    const trajectory = trajectoryChecks.split("\n").map(text => text.trim()).filter(Boolean);
    const occupied = new Set(datasetCase.checks.map(item => item.id));
    const preserve = (kind: "output" | "trajectory", texts: string[]) => {
      const prior = datasetCase.checks.filter(item => item.kind === kind);
      const unchanged = new Set(texts);
      const used = new Set<string>();
      return texts.map((text, index) => {
        const current = prior.find(item => item.text === text && !used.has(item.id));
        const edited = prior.length === texts.length && !unchanged.has(prior[index].text) && !used.has(prior[index].id)
          ? prior[index] : null;
        const check = current || edited;
        if (check) { used.add(check.id); return { ...check, text }; }
        let id = `${kind === "output" ? "R" : "T"}${index + 1}`;
        while (occupied.has(id)) id += "_";
        occupied.add(id);
        return { id, kind, text };
      });
    };
    const checks = [...preserve("output", output), ...preserve("trajectory", trajectory)];
    try { await api(`${path}/cases/${datasetCase.case_id}`, jsonBody({ query, checks, expected_revision: revision }, "PATCH")); toastOk("重回放 Case 已更新"); onSaved(); }
    catch (e: any) { toastErr("保存失败", e.message); }
    finally { setBusy(false); }
  }
  return <Dialog open onOpenChange={open => !open && !busy && onClose()}><DialogContent className="sm:max-w-[850px] max-h-[90vh] overflow-y-auto"><DialogTitle>Session 与重回放条件</DialogTitle>
    <DialogDescription>来源 {datasetCase.provenance.trace_id || datasetCase.provenance.session_id}。Checklist 默认采用首轮用户请求，可按每行一条细化。</DialogDescription>
    <label className="space-y-2">初始 Query<Textarea aria-label="初始 Query" className="min-h-[120px]" disabled={readOnly} value={query} onChange={e => setQuery(e.target.value)} /></label>
    <label className="space-y-2">输出 Checklist（每行一条）<Textarea aria-label="输出 Checklist" className="min-h-[140px]" disabled={readOnly} value={outputChecks} onChange={e => setOutputChecks(e.target.value)} /></label>
    <label className="space-y-2">轨迹 Checklist（每行一条）<Textarea aria-label="轨迹 Checklist" className="min-h-[120px]" disabled={readOnly} value={trajectoryChecks} onChange={e => setTrajectoryChecks(e.target.value)} /></label>
    {datasetCase.checks.some(check => check.evidence_mode) && <details className="rounded-lg border p-3">
      <summary className="cursor-pointer font-semibold">逐项核验方式</summary>
      <ul className="mt-2 space-y-2 text-sm">{datasetCase.checks.map(check => check.evidence_mode &&
        <li key={check.id}><Pill tone="blue">{evidenceLabels[check.evidence_mode]}</Pill> {check.text}</li>)}</ul>
    </details>}
    <details className="rounded-lg border p-3"><summary className="cursor-pointer font-semibold">原始 Session 快照</summary>
      {(datasetCase.provenance.session_snapshot?.turns || []).map((turn: any, index: number) => <div className="mt-3 space-y-2 border-t pt-3" key={index}><p className="text-xs font-semibold text-muted-foreground">第 {index + 1} 轮</p><p className="whitespace-pre-wrap break-words">{turn.prompt_text || "—"}</p><p className="whitespace-pre-wrap break-words rounded bg-muted/50 p-3">{turn.response_text || "—"}</p></div>)}
      <details className="mt-3"><summary className="cursor-pointer text-xs text-muted-foreground">完整 JSON（含工具调用）</summary><pre className="mt-2 max-h-[300px] overflow-auto whitespace-pre-wrap break-all text-xs">{JSON.stringify(datasetCase.provenance.session_snapshot, null, 2)}</pre></details>
    </details>
    <div className="flex justify-end gap-2"><Button variant="outline" onClick={onClose}>关闭</Button><Button disabled={readOnly || busy || !query.trim() || !(outputChecks.trim() || trajectoryChecks.trim())} onClick={save}>{readOnly ? "快照只读" : busy ? "保存中…" : "保存条件"}</Button></div>
  </DialogContent></Dialog>;
}
function RunDialog({ path, count, onClose, onStarted }: { path: string; count: number; onClose: () => void; onStarted: (run: DatasetRun) => void }) {
  const [concurrency, setConcurrency] = useState<number | undefined>();
  const [timeout, setTimeoutValue] = useState<number | undefined>();
  const [interactions, setInteractions] = useState<number | undefined>();
  const [busy, setBusy] = useState(false);
  async function start() {
    setBusy(true);
    try { const run = await api<DatasetRun>(`${path}/runs`, jsonBody({ concurrency, timeout_seconds: timeout, max_interactions: interactions })); toastOk("批量重回放已提交", "后台执行，可离开页面后继续查看"); onStarted(run); }
    catch (e: any) { toastErr("启动失败", e.message); }
    finally { setBusy(false); }
  }
  return <Dialog open onOpenChange={open => !open && !busy && onClose()}><DialogContent><DialogTitle>批量重回放 · {count} 条</DialogTitle>
    <DialogDescription>留空沿用租户设置，默认不限。可为本次回放填写限制，填 0 表示不限。</DialogDescription>
    <label className="space-y-2">并发数<Input type="number" aria-label="并发数" min={0} placeholder="沿用租户设置" value={concurrency ?? ""} onChange={e => setConcurrency(e.target.value === "" ? undefined : e.target.valueAsNumber)} /></label>
    <label className="space-y-2">分支总时限（秒）<Input type="number" aria-label="分支总时限" min={0} placeholder="沿用租户设置" value={timeout ?? ""} onChange={e => setTimeoutValue(e.target.value === "" ? undefined : e.target.valueAsNumber)} /></label>
    <label className="space-y-2">交互轮数上限<Input type="number" aria-label="交互轮数上限" min={0} placeholder="沿用租户设置" value={interactions ?? ""} onChange={e => setInteractions(e.target.value === "" ? undefined : e.target.valueAsNumber)} /></label>
    <div className="flex justify-end gap-2"><Button variant="outline" disabled={busy} onClick={onClose}>取消</Button><Button disabled={busy || [concurrency, timeout, interactions].some(value => value !== undefined && (!Number.isSafeInteger(value) || value < 0))} onClick={start}>{busy ? "提交中…" : "开始重回放"}</Button></div>
  </DialogContent></Dialog>;
}
function ResultDialog({ result, onClose }: { result: Record<string, any>; onClose: () => void }) {
  const unassessed = result.status === "assessment_pending" || !!result.checklist_report?.unassessed_count;
  return <Dialog open onOpenChange={open => !open && onClose()}><DialogContent className="sm:max-w-[900px] max-h-[90vh] overflow-y-auto"><DialogTitle>重回放结果</DialogTitle><DialogDescription>{result.request_id || "此条未生成重回放 Trace"}</DialogDescription>
    <div className="flex flex-wrap gap-3 text-sm"><Pill tone={result.completed ? "green" : unassessed ? "gray" : result.ok ? "amber" : "red"}>{result.completed ? "Checklist 通过" : unassessed ? "Checklist 证据不足" : result.ok ? "Checklist 未通过" : "未完成执行"}</Pill><span>交互 {result.interaction_turns ?? "—"} 轮</span><span>用时 {result.elapsed_seconds ?? "—"} 秒</span></div>
    {result.error && <p className="whitespace-pre-wrap text-destructive">{result.error}</p>}
    <p className="whitespace-pre-wrap break-words rounded-lg bg-muted/40 p-4">{result.final_response || "暂无最终回复"}</p>
    <details open className="rounded-lg border p-3"><summary className="cursor-pointer font-semibold">Checklist 判定</summary>
      {result.checklist_report?.items?.length ? <ul className="mt-3 space-y-3">
        {result.checklist_report.items.map((entry: any, index: number) => <li key={entry.id || index} className="space-y-1 border-b pb-3 last:border-0">
          <div className="flex items-start gap-2"><Pill tone={entry.satisfied ? "green" : entry.status === "unassessed" ? "gray" : "red"}>
            {entry.satisfied ? "通过" : entry.status === "unassessed" ? "证据不足" : "未通过"}
          </Pill><span className="whitespace-pre-wrap">{entry.text || entry.requirement || entry.id}</span></div>
          {(entry.evidence || entry.reason) && <p className="whitespace-pre-wrap text-xs text-muted-foreground">{typeof (entry.evidence || entry.reason) === "string" ? entry.evidence || entry.reason : JSON.stringify(entry.evidence || entry.reason)}</p>}
        </li>)}
      </ul> : <p className="mt-3 text-sm text-muted-foreground">{result.checklist_report?.judge === "unavailable" ? "裁判不可用，未能判定完成情况。" : "暂无逐项判定详情。"}</p>}
    </details>
    <details className="rounded-lg border p-3"><summary className="cursor-pointer font-semibold">交互与工具调用轨迹</summary><pre className="mt-3 max-h-[500px] overflow-auto whitespace-pre-wrap break-all text-xs">{JSON.stringify({ interactions: result.interactions, messages: result.messages, artifacts: result.artifacts }, null, 2)}</pre></details>
    <div className="flex justify-end"><Button variant="outline" onClick={onClose}>关闭</Button></div>
  </DialogContent></Dialog>;
}
