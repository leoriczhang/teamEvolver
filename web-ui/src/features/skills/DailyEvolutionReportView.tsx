import { api } from "@/api/client";
import { EntityReferences } from "@/components/EntityReferences";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ArrowLeft, ArrowRight, CalendarDays, FileDiff, GitBranch, Layers3, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";

type Section = "changes" | "outcomes";
type PromptChanges = {
  rationale: string;
  edit_summary: string;
  file_count: number;
  files: { path: string; status: string; reason: string; excerpt: string[] }[];
};
type Activity = {
  candidate_id: string;
  seq: number;
  revision: number;
  skill_name: string;
  created_at: string;
  kind: "created" | "revised" | "verdict" | "validation_blocked" | "published";
  prompt_changes?: PromptChanges | null;
  verdict?: string;
  validation_method?: string | null;
  ab_verdict?: string | null;
  reason?: string;
  published_version?: number;
};
type Report = {
  day: string;
  tenant_id: string;
  valuable: {
    rows: number;
    logical_sessions: number;
    first_business_time: string | null;
    last_business_time: string | null;
    first_ingested_at: string | null;
    last_ingested_at: string | null;
  };
  consumed_sessions: number;
  activity_count: number;
  events: Activity[];
};

const PAGE_SIZE = 20;
const MIN_DAY = "2000-01-01";
const TIME_ZONE = "Asia/Shanghai";
const dayFormatter = new Intl.DateTimeFormat("sv-SE", { timeZone: TIME_ZONE });
const timeFormatter = new Intl.DateTimeFormat("zh-CN", {
  timeZone: TIME_ZONE, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const formatTime = (time: string) => timeFormatter.format(new Date(time));
const labels = { created: "新建候选", revised: "更新候选", verdict: "验证结果", validation_blocked: "验证未启动", published: "已发布" };
const verdicts: Record<string, string> = { accept: "接受", reject: "拒绝", inconclusive: "证据不足", not_run: "未运行" };
const methods: Record<string, string> = {
  experience_review: "经验审阅（无 A/B）", candidate_execution: "候选单跑（无 A/B）", full_ab: "A/B 验证",
  historical_reevaluation: "历史重评（无 A/B）",
};
const fileStatuses: Record<string, string> = { added: "新增", deleted: "删除", modified: "修改" };

function shiftDay(day: string, delta: number) {
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + delta);
  return date.toISOString().slice(0, 10);
}

function initialDay() {
  const today = dayFormatter.format(new Date());
  const day = new URLSearchParams(window.location.search).get("report_day") || "";
  return /^\d{4}-\d{2}-\d{2}$/.test(day) && day >= MIN_DAY && day <= today
    && Number.isFinite(Date.parse(day)) && shiftDay(day, 0) === day ? day : shiftDay(today, -1);
}

function TimeRange({ label, first, last }: { label: string; first: string | null; last: string | null }) {
  return <div className="flex flex-wrap items-baseline gap-x-2">
    <dt>{label}</dt>
    <dd className="tabular-nums text-foreground">{first && last
      ? first === last ? formatTime(first) : `${formatTime(first)} 至 ${formatTime(last)}`
      : "无时间记录"}</dd>
  </div>;
}

function PromptDetails({ changes }: { changes: PromptChanges | null | undefined }) {
  if (!changes) return <p className="text-sm text-muted-foreground">此修订未留存可核对的 Prompt 变更明细。</p>;
  return <div className="space-y-3 text-sm">
    {changes.rationale && <p className="whitespace-pre-wrap break-words"><strong>进化原因：</strong><EntityReferences text={changes.rationale} /></p>}
    {changes.edit_summary && <p className="whitespace-pre-wrap break-words"><strong>记录的编辑摘要：</strong>{changes.edit_summary}</p>}
    {changes.file_count === 0 && <p className="text-muted-foreground">记录的 Bundle Diff 没有文件内容变更。</p>}
    {changes.files.map(file => <details key={file.path} className="rounded-md border px-3 py-2">
      <summary className="cursor-pointer break-all"><code>{file.path}</code>
        <span className="ml-2 text-muted-foreground">{fileStatuses[file.status] || file.status}</span>
      </summary>
      {file.reason && <p className="my-2 break-words"><EntityReferences text={file.reason} /></p>}
      {file.excerpt.length ? <div className="mt-2 space-y-0.5 rounded bg-muted/60 p-2 font-mono text-xs">
        <p className="mb-1 font-sans text-muted-foreground">差异节选（− 原文，+ 新文）</p>
        {file.excerpt.map((line, i) => <div key={i} className="whitespace-pre-wrap break-all">{line}</div>)}
      </div> : <p className="mt-2 text-muted-foreground">没有可显示的文本节选。</p>}
    </details>)}
    {changes.file_count > changes.files.length && <p className="text-muted-foreground">共 {changes.file_count} 个变更文件，此处节选 {changes.files.length} 个。</p>}
  </div>;
}

function ActivityEntry({ item }: { item: Activity }) {
  return <li className="space-y-2 border-t px-4 py-4 sm:px-5">
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
      <h3 className="break-all text-sm font-semibold">{item.skill_name} <span className="text-muted-foreground">r{item.revision}</span></h3>
      <span className="rounded-full bg-muted px-2.5 py-0.5 text-xs font-medium">{labels[item.kind]}</span>
      <time dateTime={item.created_at} className="ml-auto text-xs tabular-nums text-muted-foreground">{formatTime(item.created_at)}</time>
    </div>
    <p className="break-all font-mono text-xs text-muted-foreground">{item.candidate_id}</p>
    {(item.kind === "created" || item.kind === "revised") && <PromptDetails changes={item.prompt_changes} />}
    {item.kind === "verdict" && <p className="text-sm">
      {item.validation_method ? methods[item.validation_method] || item.validation_method : "验证方式未记录"}
      {" · "}{verdicts[item.verdict || ""] || "结果未记录"}
      {item.validation_method === "full_ab" && item.ab_verdict && ` · A/B：${verdicts[item.ab_verdict] || item.ab_verdict}`}
    </p>}
    {item.kind === "validation_blocked" && <p className="break-words text-sm">{item.reason || "未记录阻塞原因。"}</p>}
    {item.kind === "published" && <p className="text-sm">{item.published_version ? `发布版本 v${item.published_version}` : "发布版本号未记录"}</p>}
  </li>;
}

export default function DailyEvolutionReportView({ tenantId }: { tenantId: string }) {
  const [day, setDay] = useState(initialDay);
  const [section, setSection] = useState<Section>("changes");
  const [page, setPage] = useState(0);
  const [reload, setReload] = useState(0);
  const [result, setResult] = useState<{ key: string; data?: Report; error?: string }>();
  const today = dayFormatter.format(new Date());
  const yesterday = shiftDay(today, -1);
  const key = `${tenantId}:${day}:${section}:${page}:${reload}`;
  const data = result?.key === key ? result.data : undefined;
  const error = result?.key === key ? result.error : undefined;

  useEffect(() => {
    const abort = new AbortController();
    const params = new URLSearchParams({ day, section, limit: String(PAGE_SIZE), offset: String(page * PAGE_SIZE) });
    api<Report>(`/api/skill-evolution/daily-report?${params}`, { signal: abort.signal })
      .then(data => {
        if (data.tenant_id !== tenantId || data.day !== day) throw new Error("日报与当前租户或日期不匹配。");
        if (!abort.signal.aborted) setResult({ key, data });
      })
      .catch(error => { if (!abort.signal.aborted) setResult({ key, error: error instanceof Error ? error.message : "加载失败" }); });
    return () => abort.abort();
  }, [tenantId, day, section, page, key]);

  function selectDay(next: string) {
    if (!next || next < MIN_DAY || next > today) return;
    const url = new URL(window.location.href);
    url.searchParams.set("report_day", next);
    window.history.replaceState(null, "", url.toString());
    setDay(next);
    setPage(0);
  }

  return <div className="space-y-5">
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-card px-4 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <CalendarDays className="size-4 text-muted-foreground" aria-hidden />
        <label htmlFor="evolution-report-day" className="text-sm font-medium">日报日期</label>
        <Button variant="outline" size="icon" aria-label="前一天" disabled={day <= MIN_DAY} onClick={() => selectDay(shiftDay(day, -1))}><ArrowLeft /></Button>
        <Input id="evolution-report-day" className="w-37" type="date" min={MIN_DAY} max={today} value={day} onChange={e => selectDay(e.target.value)} />
        <Button variant="outline" size="icon" aria-label="后一天" disabled={day >= today} onClick={() => selectDay(shiftDay(day, 1))}><ArrowRight /></Button>
        <Button variant="ghost" onClick={() => selectDay(yesterday)} disabled={day === yesterday}>昨天</Button>
      </div>
      <span className="text-xs text-muted-foreground">北京时间 · 00:00 至次日 00:00{day === today ? " · 今日尚未结束" : ""}</span>
    </div>

    {error ? <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg border p-4 text-sm">
      <span>日报加载失败：{error}</span>
      <Button variant="outline" size="sm" onClick={() => setReload(n => n + 1)}><RefreshCw /> 重试</Button>
    </div> : !data ? <p role="status" className="rounded-lg border p-4 text-sm text-muted-foreground">正在加载进化日报…</p> : <>
      <div className="grid gap-3 sm:grid-cols-3">
        {([
          ["有效轨迹", data.valuable.logical_sessions, "按 MA 连接和父 Session 去重", GitBranch],
          ["有效入库记录", data.valuable.rows, "通过筛选的原始入库条数", Layers3],
          ["参与进化的 Session", data.consumed_sessions, "按实际消费时间计，可包含早先入库的 Session", FileDiff],
        ] as const).map(([label, value, note, Icon]) => <div key={label} className="min-w-0 rounded-lg border bg-card p-4">
          <div className="flex items-center gap-2 text-sm font-medium"><Icon className="size-4 text-muted-foreground" aria-hidden />{label}</div>
          <p className="my-1 text-3xl font-semibold tracking-tight tabular-nums">{value.toLocaleString("zh-CN")}</p>
          <p className="text-xs text-muted-foreground">{note}</p>
        </div>)}
      </div>
      {data.valuable.rows > 0 && <dl className="flex flex-wrap gap-x-6 gap-y-1 px-1 text-xs text-muted-foreground">
        <TimeRange label="有效轨迹业务发生时间" first={data.valuable.first_business_time} last={data.valuable.last_business_time} />
        <TimeRange label="系统入库时间" first={data.valuable.first_ingested_at} last={data.valuable.last_ingested_at} />
      </dl>}
    </>}

    <section className="rounded-lg border bg-card" aria-label="进化活动">
      <div className="flex flex-wrap items-center gap-2 px-4 py-3 sm:px-5">
        <Button size="sm" variant={section === "changes" ? "secondary" : "ghost"} aria-pressed={section === "changes"}
          onClick={() => { setSection("changes"); setPage(0); }}>Prompt 变更</Button>
        <Button size="sm" variant={section === "outcomes" ? "secondary" : "ghost"} aria-pressed={section === "outcomes"}
          onClick={() => { setSection("outcomes"); setPage(0); }}>验证与发布</Button>
        {data && <span className="ml-auto text-xs tabular-nums text-muted-foreground">{data.activity_count} 条活动</span>}
      </div>
      {data && (data.events.length ? <ul>{data.events.map(item => <ActivityEntry key={`${item.candidate_id}:${item.seq}`} item={item} />)}</ul>
        : <p className="border-t px-4 py-6 text-sm text-muted-foreground">{section === "changes" ? "这一天没有记录到进化产生的候选修订。" : "这一天没有记录到验证或发布活动。"}</p>)}
      {data && (page > 0 || data.activity_count > PAGE_SIZE) && <div className="flex items-center justify-end gap-2 border-t px-4 py-3">
        <Button size="sm" variant="outline" disabled={page === 0} onClick={() => setPage(p => p - 1)}>上一页</Button>
        <span className="text-xs text-muted-foreground">第 {page + 1} 页</span>
        <Button size="sm" variant="outline" disabled={(page + 1) * PAGE_SIZE >= data.activity_count} onClick={() => setPage(p => p + 1)}>下一页</Button>
      </div>}
    </section>
  </div>;
}
