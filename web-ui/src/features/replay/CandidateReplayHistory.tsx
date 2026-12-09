import { ArrowLeft, ArrowUpRight, ChevronRight, History } from "lucide-react";
import { useEffect, useState } from "react";

import { api } from "@/api/client";
import { Pill } from "@/components/common";
import { WorkspaceHero, WorkspacePanelHeading } from "@/components/WorkspaceSections";
import { maSessionUrl } from "@/components/maSessionLink";
import { Button } from "@/components/ui/button";
import type { ReplaySide } from "@/features/replay/api/client";
import { formatMetric } from "@/features/skills/dashboard/CandidateReplayEvidence";

type Member = { skill_name: string; revision?: number | null; candidate_id?: string; tree_sha256?: string };
export type CandidateReplayRun = {
  run_id: string;
  title?: string;
  treatment?: string;
  subject_id: string;
  created_at: string;
  finished_at?: string;
  status: string;
  verdict?: string;
  members: Member[];
};
type Detail = CandidateReplayRun & {
  reason?: string;
  cases: { case_id: string; title?: string; query?: string; baseline?: ReplaySide; candidate?: ReplaySide }[];
};

const PAGE_SIZE = 20;
const PENDING = ["queued", "running", "reconciling", "retry_wait", "waiting_external"];
const METRICS = [
  ["interaction_turns", "交互轮次"],
  ["total_tokens", "Token 消耗"],
  ["tool_call_count", "工具调用次数"],
] as const;
const timeFormat = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", dateStyle: "medium", timeStyle: "medium", hour12: false,
});

export function replayHistoryState(run: CandidateReplayRun) {
  if (run.status === "failed") return { label: "运行失败", tone: "red" } as const;
  if (PENDING.includes(run.status)) return { label: run.status === "queued" ? "排队中" : "回放中", tone: "blue" } as const;
  if (run.verdict === "accept") return { label: "通过", tone: "green" } as const;
  if (run.verdict === "reject") return { label: "未通过", tone: "red" } as const;
  if (run.verdict === "inconclusive") return { label: "无法确定", tone: "amber" } as const;
  if (run.status === "cancelled") return { label: "已取消", tone: "gray" } as const;
  return { label: run.finished_at ? "已结束" : "状态未记录", tone: "gray" } as const;
}

function RunState({ run }: { run: CandidateReplayRun }) {
  const { label, tone } = replayHistoryState(run);
  return <Pill tone={tone}>{label}</Pill>;
}

function SkillGroup({ members, detail = false }: { members: Member[]; detail?: boolean }) {
  return <ul className={detail ? "grid gap-2 sm:grid-cols-2 lg:grid-cols-3" : "flex flex-wrap gap-1.5"}>
    {members.map(member => <li key={member.skill_name} className={detail
      ? "min-w-0 rounded-lg border border-border bg-surface-subtle px-3 py-2"
      : "rounded border border-border bg-surface-subtle px-2 py-1 text-xs"}>
      <span className="break-words font-semibold">{member.skill_name}</span>
      {member.revision != null && <span className="ml-2 font-mono text-accent">r{member.revision}</span>}
      {detail && <div className="mt-1 break-all text-xs text-muted-foreground">
        {member.candidate_id || "候选 ID 未记录"}
        {member.tree_sha256 && <span className="ml-2 font-mono" title={member.tree_sha256}>{member.tree_sha256.slice(0, 12)}</span>}
      </div>}
    </li>)}
  </ul>;
}

function Side({ side, baseline }: { side?: ReplaySide; baseline: boolean }) {
  const link = maSessionUrl(side?.session_id);
  const checklist = side?.checklist_report;
  const title = baseline ? (side?.source === "original_session" ? "原会话" : "基线") : "候选回放";
  return <section aria-label={title} className={`min-w-0 rounded-lg border border-border border-t-2 p-4 ${baseline
    ? "replay-compare-base" : "replay-compare-candidate"}`}>
    <h4 className="font-semibold">{title}</h4>
    <div className="mt-2 min-h-12 text-xs">
      {link ? <a href={link} target="_blank" rel="noreferrer"
        className="inline-flex items-center gap-1 font-semibold text-primary underline underline-offset-2">
        在方舟打开{title}<ArrowUpRight className="size-3.5" />
      </a> : <span className="text-muted-foreground">{side?.session_id ? "该会话没有方舟链接" : "未记录会话 ID"}</span>}
      {side?.session_id && <p className="mt-1 break-all font-mono text-muted-foreground">{side.session_id}</p>}
    </div>
    <dl className="my-3 grid grid-cols-3 gap-2 border-y border-border py-3">
      {METRICS.map(([key, label]) => <div key={key} className="min-w-0">
        <dt className="text-xs text-muted-foreground">{label}</dt>
        <dd className="mt-1 break-words font-mono text-sm font-semibold tabular-nums sm:text-base">{formatMetric(side?.[key])}</dd>
      </div>)}
    </dl>
    {side?.error && <p className="mb-3 break-words text-xs text-destructive">{side.error}</p>}
    {side?.status === "historical_waiting" && <p className="mb-3 text-xs text-muted-foreground">回放仍在执行，指标只计已完成的轮次。</p>}
    {checklist?.total ? <details open className="text-xs">
      <summary className="cursor-pointer font-semibold">验收清单 · {checklist.satisfied_count ?? "—"}/{checklist.total}
        {!!checklist.unassessed_count && ` · ${checklist.unassessed_count} 项证据不足`}</summary>
      <ul className="mt-2 space-y-2">
        {checklist.items?.map((item, index) => <li key={item.id || index} className="border-l-2 border-border pl-2">
          <div className="flex items-start gap-2">
            <Pill tone={item.satisfied ? "green" : item.status === "unassessed" ? "gray" : "amber"}>
              {item.satisfied ? "通过" : item.status === "unassessed" ? "证据不足" : "未通过"}
            </Pill>
            <span>{item.text}</span>
          </div>
          {item.evidence && <p className="mt-1 text-muted-foreground">{item.evidence}</p>}
        </li>)}
      </ul>
    </details> : <p className="text-xs text-muted-foreground">暂无验收结果</p>}
    {side?.final_response && <details className="mt-3 border-t border-border pt-2 text-xs">
      <summary className="cursor-pointer font-semibold">回复摘录</summary>
      <p className="mt-2 max-h-60 overflow-auto whitespace-pre-wrap break-words text-muted-foreground">{side.final_response}</p>
    </details>}
  </section>;
}

export default function CandidateReplayHistory({ active, initialRunId, candidateId, validating }: {
  active: boolean; initialRunId?: string; candidateId?: string; validating?: boolean;
}) {
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState<string | null>(initialRunId ?? null);
  const [list, setList] = useState<{ runs: CandidateReplayRun[]; has_more: boolean } | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState("");
  const [listError, setListError] = useState("");
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    setListError("");
    async function load() {
      try {
        const value = await api<{ runs: CandidateReplayRun[]; has_more: boolean }>(
          `/api/replays/skill?limit=${PAGE_SIZE}&offset=${page * PAGE_SIZE}${candidateId ? `&candidate_id=${encodeURIComponent(candidateId)}` : ""}`,
          { signal: controller.signal });
        if (controller.signal.aborted) return;
        setList(value);
        setListError("");
        if (validating || value.runs.some(run => PENDING.includes(run.status))) timer = setTimeout(load, 15_000);
      } catch (e) {
        if (!controller.signal.aborted) setListError(e instanceof Error ? e.message : "读取回放记录失败");
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [active, page, refresh, candidateId, validating]);
  useEffect(() => {
    if (!active || !selected) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    setError("");
    async function load() {
      try {
        if (selected) {
          const value = await api<Detail>(`/api/replays/skill/${encodeURIComponent(selected)}?view=history`, { signal: controller.signal });
          if (controller.signal.aborted) return;
          setDetail(value);
          if (PENDING.includes(value.status)) timer = setTimeout(load, 15_000);
        }
        setError("");
      } catch (e) {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "读取回放记录失败");
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [active, selected, refresh]);

  return <div className={candidateId ? "candidate-replay-history" : "workspace-page"}>
    {!candidateId && <WorkspaceHero icon={History} label="REPLAY HISTORY" title="候选回放记录"
      description="每条记录保留当时提交的候选组合和结果，后续更新不会覆盖历史。"
      actions={<Button variant="outline" size="sm" onClick={() => setRefresh(n => n + 1)}>刷新</Button>} />}
    <div className={candidateId && !selected ? "" : "workspace-library"}>
      <aside className="workspace-panel workspace-directory" aria-label="回放目录">
        <WorkspacePanelHeading title="回放目录" actions={<>
          <span className="workspace-caption">第 {page + 1} 页</span>
          {candidateId && <Button variant="outline" size="sm" onClick={() => setRefresh(n => n + 1)}>刷新回放</Button>}
        </>} />
        {listError && <p role="alert" className="workspace-directory-notice text-destructive">{listError}</p>}
        <ul className="workspace-directory-list">
          {list?.runs.map(run => <li key={run.run_id}><button type="button" aria-pressed={run.run_id === selected}
            onClick={() => { if (run.run_id !== selected) { setError(""); setDetail(null); setSelected(run.run_id); } }}
            className="workspace-directory-item">
            <span className="workspace-icon workspace-lavender"><History aria-hidden="true" size={16} /></span>
            <span className="workspace-directory-copy">
              <strong>{run.title || run.subject_id}</strong>
              <small>{timeFormat.format(new Date(run.created_at))}</small>
              <small>{replayHistoryState(run).label}</small>
            </span>
            <ChevronRight className="size-4 text-muted-foreground" aria-hidden="true" />
          </button></li>)}
        </ul>
        {!listError && !list && <p className="p-4 text-sm text-muted-foreground">正在读取回放记录…</p>}
        {list?.runs.length === 0 && <p className="p-4 text-sm text-muted-foreground">暂无回放记录。</p>}
        {(page > 0 || list?.has_more) && <div className="workspace-panel-heading">
          <Button size="sm" variant="outline" disabled={page === 0} onClick={() => { setList(null); setPage(n => n - 1); }}>上一页</Button>
          <Button size="sm" variant="outline" disabled={!list?.has_more} onClick={() => { setList(null); setPage(n => n + 1); }}>下一页</Button>
        </div>}
      </aside>
      {(!candidateId || selected) && <div className="dataset-detail-stack" aria-label="回放详情">
        {selected && <div className="workspace-tools"><Button variant="outline" size="sm" onClick={() => { setSelected(null); setError(""); }}>
          <ArrowLeft aria-hidden="true" className="size-4" />返回回放记录
        </Button></div>}
        {error && <p role="alert" className="workspace-panel p-3 text-sm text-destructive">{error}</p>}
    {selected ? detail?.run_id === selected ? <>
      <section className="workspace-panel overflow-hidden">
        <header className="workspace-detail-heading">
        <div className="workspace-kicker">REPLAY / {detail.run_id}</div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2>{detail.cases[0]?.title || detail.title || detail.treatment || detail.subject_id}</h2>
          <RunState run={detail} />
        </div>
        <p className="text-xs text-muted-foreground">开始 {timeFormat.format(new Date(detail.created_at))}
          {detail.finished_at && ` · 结束 ${timeFormat.format(new Date(detail.finished_at))}`} · 北京时间</p>
        </header>
        <div className="space-y-2 p-4">
        <h3 className="text-sm font-semibold">本次回放固定的候选技能 · {detail.members.length} 个</h3>
        <SkillGroup members={detail.members} detail />
        {detail.reason && detail.reason !== "completed" && <p className="break-words text-xs text-muted-foreground">{detail.reason}</p>}
        </div>
      </section>
      {detail.cases.map((item, index) => <article key={item.case_id} className="workspace-panel overflow-hidden">
        <div className="workspace-panel-heading"><h3>用例 {index + 1}{item.title && ` · ${item.title}`}</h3></div>
        <div className="space-y-3 p-4">
        {item.query && <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer">查看回放任务</summary>
          <p className="mt-2 whitespace-pre-wrap break-words">{item.query}</p>
        </details>}
        {item.baseline?.source === "original_session" && <p className="text-xs text-muted-foreground">
          原会话按实际交互统计，回放可能合并原任务；轮次和用量供对照。
        </p>}
        <div className="grid gap-3 md:grid-cols-2"><Side side={item.baseline} baseline /><Side side={item.candidate} baseline={false} /></div>
        </div>
      </article>)}
      {!detail.cases.length && <p className="text-sm text-muted-foreground">这次评估没有执行回放用例。</p>}
    </> : !error && <p className="workspace-panel p-4 text-sm text-muted-foreground">正在读取回放详情…</p> :
      <div className="workspace-panel workspace-placeholder"><History size={26} aria-hidden="true" />
        <h2>原会话与候选对照</h2><p>选择一条回放，查看用例、验收结果和原始会话。</p>
      </div>}
      </div>}
    </div>
  </div>;
}
