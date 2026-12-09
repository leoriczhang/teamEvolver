import { ArrowUpRight, CalendarDays, ChevronRight, ClipboardCheck, FileText, History, RefreshCw } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";

import { api } from "@/api/client";
import { Pill } from "@/components/common";
import { Button } from "@/components/ui/button";
import type { Navigate } from "@/consoleNavigation";
import type { Candidate } from "./api/client";
import { candidateBaseline } from "./provenance";
import SetupChecklist from "./dashboard/SetupChecklist";
import RunningTasks from "./dashboard/RunningTasks";
import WorkbenchStatistics from "./dashboard/WorkbenchStatistics";

const PREVIEW_SIZE = 5;
const POLL_MS = 15_000;
type CandidatePage = { candidates: Candidate[]; has_more?: boolean };
type Data<T> = { value?: T; error?: boolean };
type Row = { id: string; title: string; description: string; status: ReactNode; open: () => void };
const time = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
});

export default function ConsoleHome({ canManage, navigate }: { canManage: boolean; navigate: Navigate }) {
  const [open, setOpen] = useState<Data<CandidatePage>>({});
  const [published, setPublished] = useState<Data<CandidatePage>>({});
  const [refresh, setRefresh] = useState(0);
  const [refreshing, setRefreshing] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      setRefreshing(true);
      const read = <T,>(request: Promise<T>, save: (update: (previous: Data<T>) => Data<T>) => void) =>
        request.then(value => { if (!signal.aborted) save(() => ({ value })); },
          () => { if (!signal.aborted) save(previous => ({ ...previous, error: true })); });
      await Promise.all([
        read(api<CandidatePage>("/api/skill-candidates?scope=open&compact=true&limit=40", { signal }), setOpen),
        read(api<CandidatePage>(`/api/skill-candidates?scope=published&compact=true&limit=${PREVIEW_SIZE}`, { signal }), setPublished),
      ]);
      if (!signal.aborted) {
        setRefreshing(false);
        timer = setTimeout(load, POLL_MS);
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [refresh]);

  function candidateRow(item: Candidate, lane: "todo" | "published"): Row {
    const name = item.skill_name || item.candidate_skill_name || item.job_id;
    const date = Date.parse(item.decided_at || item.decision?.decided_at || "");
    const version = item.published_version ?? item.decision?.version;
    const phase = item.operation_error?.phase;
    return {
      id: item.job_id,
      title: name,
      description: lane === "published"
        ? `${version == null ? "版本未记录" : `正式 v${version}`}${Number.isFinite(date) ? ` · ${time.format(date)}` : ""}`
        : `${candidateBaseline(item)}${item.candidate_revision ? ` · 候选 r${item.candidate_revision}` : ""}`,
      status: lane === "published" ? <Pill tone="green">已发布</Pill>
        : phase ? <Pill tone="red">{phase === "publish" ? "发布失败" : "验证失败"}</Pill>
        : item.evaluation?.status === "blocked" ? <Pill tone="amber">验证受阻</Pill>
        : item.evaluation?.recommended_publish ? <Pill tone="green">待发布</Pill>
        : <Pill tone="amber">{item.evaluation?.status ? "待评审" : "待验证"}</Pill>,
      open: () => navigate(lane === "published" ? "publications" : "candidates", { candidate: item.job_id }),
    };
  }

  const todo = (open.value?.candidates || []).filter(item => item.review_status !== "validating");
  const ranked = [...todo].sort((a, b) => Number(Boolean(b.operation_error || b.evaluation?.status === "blocked"))
    - Number(Boolean(a.operation_error || a.evaluation?.status === "blocked")));
  return <div className="workspace-page console-home">
    <header className="console-home-header">
      <div>
        <div className="workspace-kicker">TEAM WORKSPACE</div>
        <h1>工作台</h1>
        <p>查看租户统计，跟进候选、运行任务和最新发布。</p>
      </div>
      <div className="console-home-tools">
        <Button variant="outline" size="sm" onClick={() => navigate("evolution-calendar")}><CalendarDays aria-hidden="true" />进化日历</Button>
        {canManage && <Button variant="outline" size="sm" onClick={() => navigate("daily-evolution-report")}><FileText aria-hidden="true" />进化日报</Button>}
        <Button variant="ghost" size="icon-sm" aria-label="刷新工作台" title="刷新工作台" disabled={refreshing}
          onClick={() => setRefresh(n => n + 1)}><RefreshCw aria-hidden="true" /></Button>
      </div>
    </header>
    {canManage && <WorkbenchStatistics refresh={refresh} navigate={navigate} />}
    <div className="console-home-board">
      <Lane title="待处理" tone="honey" Icon={ClipboardCheck} ready={!!open.value} error={open.error}
        more={todo.length > PREVIEW_SIZE || open.value?.has_more} action="全部候选" onAction={() => navigate("candidates")}
        empty={open.value?.has_more ? "最近更新的候选中暂无待处理项。" : "暂无待处理候选。"}
        rows={ranked.slice(0, PREVIEW_SIZE).map(item => candidateRow(item, "todo"))} />
      <RunningTasks refresh={refresh} />
      <Lane title="最近发布" tone="sage" Icon={History} ready={!!published.value} error={published.error}
        more={published.value?.has_more} action="发布历史" onAction={() => navigate("publications")} empty="暂无发布记录。"
        rows={(published.value?.candidates || []).map(item => candidateRow(item, "published"))} />
    </div>
    {canManage && <SetupChecklist active onNavigate={view => navigate(view as Parameters<Navigate>[0])} />}
  </div>;
}

function Lane({ title, tone, Icon, rows, ready, error, empty, more, action, onAction }: {
  title: string; tone: string; Icon: typeof History; rows: Row[];
  ready: boolean; error?: boolean; empty: string; more?: boolean; action: string; onAction: () => void;
}) {
  return <section className={`console-lane console-lane-${tone}`} aria-label={title}>
    <header>
      <span className={`workspace-icon workspace-${tone}`}><Icon size={17} aria-hidden="true" /></span>
      <h2>{title}</h2>
    </header>
    {error && <p role="status" className="console-lane-notice">部分数据暂未取得{rows.length ? "，已保留可用记录。" : "。"}</p>}
    {rows.length > 0 ? <ul>
      {rows.map(row => <li key={row.id}>
        <button type="button" className="console-lane-row" onClick={row.open}>
          <span className="console-lane-copy"><strong>{row.title}</strong><small>{row.description}</small></span>
          {row.status}<ChevronRight size={14} aria-hidden="true" />
        </button>
      </li>)}
    </ul> : !error && <p className="console-lane-notice">{ready ? empty : "正在读取…"}</p>}
    <footer>
      {more && <span>显示近期记录</span>}
      <button type="button" onClick={onAction}>{action}<ArrowUpRight size={13} aria-hidden="true" /></button>
    </footer>
  </section>;
}
