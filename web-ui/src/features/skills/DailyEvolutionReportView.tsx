import { ArrowLeft, ArrowRight, CalendarDays, Download, RefreshCw } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api } from "@/api/client";
import { maSessionUrl } from "@/components/maSessionLink";
import { WorkspaceHero } from "@/components/WorkspaceSections";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { ReplaySide } from "@/features/replay/api/client";
import "./dailyReport.css";
import reportCss from "./dailyReport.css?raw";

type Source = { session_id: string; native_session_id?: string; title?: string; business_time?: string; ingested_at?: string };
type Changes = { rationale: string; edit_summary: string; file_count: number;
  files: { path: string; status: string; reason: string; excerpt: string[] }[] };
type Activity = {
  candidate_id: string; seq: number; revision: number; skill_name: string; created_at: string;
  kind: "candidate" | "published"; candidate_status?: string;
  prompt_changes?: Changes | null; sources?: Source[]; base_version?: number;
  verdict?: string; validation_method?: string; published_version?: number;
  historical_replay?: { run_id: string; candidate_revision: number; checklist_passed: number; checklist_total: number };
};
type Replay = {
  run_id: string; title: string; verdict?: string; created_at: string; finished_at?: string;
  baseline_versions?: Record<string, string | number>;
  members: { skill_name: string; candidate_id?: string; revision?: number | string }[];
  cases: { case_id: string; title?: string; baseline?: ReplaySide; candidate?: ReplaySide }[];
};
type Category = "regressed" | "unresolved" | "retained" | "improved";
type Summary = {
  groups: Record<Category, { title: string; finding: string; case_count: number;
    evidence: { run_id: string; case_id: string; case: string; requirement: string; before: string; after: string }[] }[]>;
};
type BriefChange = { event_key: string; skill: string; path: string; action: string; text: string };
type BriefExperience = { event_key: string; skill: string; path: string; text: string | null };
type Brief = {
  changes: BriefChange[];
  experiences: BriefExperience[];
  unavailable: ("changes" | "experiences")[];
  historical_incomplete: boolean;
};
type Report = {
  day: string; tenant_id: string; start: string; end: string; replay_start: string; events: Activity[]; replays: Replay[];
  summary?: Summary;
  brief: Brief;
};
const MIN_DAY = "2000-01-01";
const TIME_ZONE = "Asia/Shanghai";
const dayFormatter = new Intl.DateTimeFormat("sv-SE", { timeZone: TIME_ZONE });
const timeFormatter = new Intl.DateTimeFormat("zh-CN", {
  timeZone: TIME_ZONE, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const fmtDate = (value?: string) => value ? timeFormatter.format(new Date(value)) : "未记录";
const fmt = (value: unknown) => typeof value === "number" ? value.toLocaleString("zh-CN") : "—";
const originalMetricReasons: Record<string, string> = {
  original_model_usage_incomplete: "原事件缺少完整用量",
  original_event_range_unverified: "无法确认原会话统计范围",
  original_archive_unavailable: "原会话归档不可读取",
};
function baselineMetric(side: ReplaySide | undefined, key: "interaction_turns" | "total_tokens" | "tool_call_count") {
  if (side?.source !== "original_session" || key === "interaction_turns" || typeof side?.[key] === "number") {
    return fmt(side?.[key]);
  }
  const reason = side.metrics_missing?.[key];
  return <>— <small>{(reason && originalMetricReasons[reason]) || "历史快照未记录"}</small></>;
}
const verdicts: Record<string, string> = { accept: "通过", reject: "未通过", inconclusive: "证据不足", not_run: "未运行" };
const methods: Record<string, string> = { experience_only: "经验检查", experience_review: "经验审阅",
  candidate_execution: "候选单跑", full_ab: "双分支 A/B", historical_reevaluation: "历史重评" };
const fileStates: Record<string, string> = { added: "新增", deleted: "删除", modified: "修改" };
const eventKey = (item: Activity) => `${item.candidate_id}:${item.seq}`;
const outputLabel = (item: Activity) => item.kind === "published"
  ? `已发布${item.published_version ? ` v${item.published_version}` : ""}`
  : `${item.candidate_status === "validating" ? "验证中" : "待审候选"} r${item.revision}`;

function shiftDay(day: string, delta: number) {
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + delta);
  return date.toISOString().slice(0, 10);
}

function initialDay() {
  const yesterday = shiftDay(dayFormatter.format(new Date()), -1);
  const day = new URLSearchParams(window.location.search).get("report_day") || "";
  return /^\d{4}-\d{2}-\d{2}$/.test(day) && day >= MIN_DAY && day <= yesterday
    && Number.isFinite(Date.parse(day)) && shiftDay(day, 0) === day ? day : yesterday;
}

async function loadReport(tenantId: string, day: string, signal: AbortSignal): Promise<Report | null> {
  const value = await api<{ tenant_id: string; day: string; report: Omit<Report, "day" | "tenant_id"> | null }>(
    `/api/skill-evolution/daily-report?${new URLSearchParams({ day })}`, { signal },
  );
  if (value.tenant_id !== tenantId || value.day !== day) throw new Error("日报与当前租户或日期不匹配。");
  return value.report ? { ...value.report, day, tenant_id: tenantId } : null;
}

function SessionLink({ id, label }: { id?: string; label?: string }) {
  const href = maSessionUrl(id);
  return href ? <a href={href} target="_blank" rel="noopener noreferrer">{label || id} ↗</a> : <span>{label || id || "未记录会话"}</span>;
}

function Revision({ item }: { item: Activity }) {
  const changes = item.prompt_changes;
  return <div className="te-daily-revision">
    <div className="te-daily-row">
      <strong>候选 r{item.revision}</strong>
      <time dateTime={item.created_at}>{fmtDate(item.created_at)}</time>
    </div>
    {item.verdict && <p>{methods[item.validation_method || ""] || "验证方式未记录"} · {verdicts[item.verdict] || "结论未记录"}</p>}
    {item.historical_replay && item.kind === "published" && <p>发布快照来自候选 r{item.historical_replay.candidate_revision}，
      回放验收 {item.historical_replay.checklist_passed}/{item.historical_replay.checklist_total}。</p>}
    {changes ? <>
      <p className="te-daily-note">{item.base_version ? `相对记录的基线（Skill v${item.base_version}）`
          : "按原记录展示差异；比较基线未记录"} · {changes.file_count} 个文件</p>
      {(changes.edit_summary || changes.rationale) && <p className="te-daily-action">{changes.edit_summary || changes.rationale}</p>}
      {!!changes.files.length && <details>
        <summary>查看文件差异 · {changes.files.length}{changes.file_count > changes.files.length ? ` / ${changes.file_count}` : ""} 个节选</summary>
        {changes.files.map(file => <div className="te-daily-file" key={file.path}>
          <div><span className="te-daily-tag">{fileStates[file.status] || file.status}</span> <code>{file.path}</code></div>
          {file.reason && <p>{file.reason}</p>}
          {file.excerpt.length > 0 && <pre>{file.excerpt.join("\n")}</pre>}
        </div>)}
      </details>}
    </> : <p className="te-daily-note">这次记录没有可核对的文件差异。</p>}
    {item.sources?.length ? <details>
      <summary>来源会话 · {item.sources.length} 条</summary>
      <ul className="te-daily-sources">{item.sources.map(source => <li key={source.session_id}>
        <SessionLink id={source.native_session_id || source.session_id} label={source.title || source.native_session_id || source.session_id} />
        <small>发生 {fmtDate(source.business_time)} · 入库 {fmtDate(source.ingested_at)}</small>
      </li>)}</ul>
    </details> : <p className="te-daily-note">该修订未留存可核对的来源会话。</p>}
  </div>;
}

function SkillBrief({ report }: { report: Report }) {
  const changes = new Map<string, BriefChange[]>();
  for (const change of report.brief.changes) {
    const entries = changes.get(change.event_key) || [];
    entries.push(change);
    changes.set(change.event_key, entries);
  }
  return <section id="daily-skills">
    <h2><span>01</span> Skill 改动简报</h2>
    <p className="te-daily-note">按实际发布版本和归并后的候选列出，每项最多两条主要变化。</p>
    {report.brief.historical_incomplete && <p className="te-daily-note">部分历史版本未留存完整差异，仅展示可核对的内容。</p>}
    {report.brief.unavailable.includes("changes") && <p className="te-daily-note">部分改动摘要缺失，可展开查看版本证据。</p>}
    {(["published", "candidate"] as const).map(kind => {
      const items = report.events.filter(item => item.kind === kind);
      return <div key={kind}>
        <h3>{kind === "published" ? "已发布版本" : "归并后候选"} · {items.length}</h3>
        {items.map(item => <article className="te-daily-card" id={`daily-event-${eventKey(item)}`} key={eventKey(item)}>
          <div className="te-daily-row"><strong>{item.skill_name}</strong>
            <span className="te-daily-tag" data-state={item.kind}>{outputLabel(item)}</span></div>
          {changes.has(eventKey(item)) && <ul className="te-daily-brief-list">
            {(changes.get(eventKey(item)) || []).map((entry, index) => <li key={index}>
              <span className="te-daily-tag" data-action={entry.action}>{fileStates[entry.action]}</span>
              <div>{entry.text}</div>
            </li>)}
          </ul>}
          <details className="te-daily-evidence"><summary>查看版本与来源</summary><Revision item={item} /></details>
        </article>)}
      </div>;
    })}
  </section>;
}

function ExperienceBrief({ report }: { report: Report }) {
  const byOutput = new Map<string, BriefExperience[]>();
  for (const note of report.brief.experiences) {
    const notes = byOutput.get(note.event_key) || [];
    notes.push(note);
    byOutput.set(note.event_key, notes);
  }
  const nameOf = (note: BriefExperience) => note.path.slice(note.path.lastIndexOf("/") + 1).replace(/\.md$/i, "");
  return <section id="daily-experiences">
    <h2><span>02</span> 经验摘要</h2>
    <p className="te-daily-note">只统计最终版本中相对基线新增的经验主题。</p>
    {(["published", "candidate"] as const).map(kind => {
      const groups = report.events.filter(item => item.kind === kind && byOutput.has(eventKey(item)));
      const notes = groups.flatMap(item => byOutput.get(eventKey(item)) || []);
      const example = notes.find(note => note.text);
      const label = kind === "published" ? "已发布" : "待审候选";
      return <article className="te-daily-card" key={kind}>
        <h3>{label} · {notes.length} 个可核对的新增主题</h3>
        {example && <p><strong>{nameOf(example)}</strong>：{example.text} <a href={`#daily-event-${example.event_key}`}>来源 ↘</a></p>}
        {notes.length > 0 && <details><summary>展开{label}主题清单</summary>
          {groups.map(item => <details key={eventKey(item)}>
            <summary>{item.skill_name} · {outputLabel(item)} · {byOutput.get(eventKey(item))?.length} 个主题</summary>
            <ul>{byOutput.get(eventKey(item))?.map(note => <li key={note.path}>{nameOf(note)}{note.text && `：${note.text}`}</li>)}</ul>
            <a className="te-daily-note" href={`#daily-event-${eventKey(item)}`}>查看来源 ↘</a>
          </details>)}
        </details>}
      </article>;
    })}
  </section>;
}

function ReplayResult({ run }: { run: Replay }) {
  const verdict = run.verdict === "accept" || run.verdict === "reject" ? verdicts[run.verdict] : "已逐项对照";
  const versions = Object.entries(run.baseline_versions || {}).map(([skill, version]) => `${skill} v${version}`).join(" · ");
  return <article className="te-daily-card" id={`run-${run.run_id}`}>
    <div className="te-daily-row"><h3>{run.title}</h3><span className="te-daily-tag" data-state={run.verdict}>{verdict}</span></div>
    <p className="te-daily-note">发起 {fmtDate(run.created_at)} · 完成 {fmtDate(run.finished_at)}</p>
    <p>{run.members.map(m => `${m.skill_name}${m.revision != null ? ` r${m.revision}` : ""}`).join(" · ")}</p>
    {run.cases.map((item, index) => <div key={item.case_id} className="te-daily-case" id={`case-${run.run_id}:${item.case_id}`}>
      <div className="te-daily-note">{item.title || `用例 ${index + 1}`}</div>
      <div className="te-daily-table">
        <table><thead><tr><th scope="col">对照指标</th>
          <th scope="col">{item.baseline?.source === "original_session" ? "原会话" : versions || "基线（版本未记录）"}<br />
            <SessionLink id={item.baseline?.session_id} label={maSessionUrl(item.baseline?.session_id) ? "打开方舟会话" : undefined} /></th>
          <th scope="col">候选回放<br />
            <SessionLink id={item.candidate?.session_id} label={maSessionUrl(item.candidate?.session_id) ? "打开方舟会话" : undefined} /></th></tr></thead>
          <tbody>
            {([["交互轮次", "interaction_turns"], ["Token 消耗", "total_tokens"], ["工具调用", "tool_call_count"]] as const)
              .map(([label, key]) => <tr key={key}><th scope="row">{label}</th>
                <td>{baselineMetric(item.baseline, key)}</td><td>{fmt(item.candidate?.[key])}</td></tr>)}
            <tr><th scope="row">验收清单</th>{[item.baseline, item.candidate].map((side, i) => <td key={i}>
              {side?.checklist_report?.total ? `${side.checklist_report.satisfied_count ?? "—"} / ${side.checklist_report.total}` : "—"}</td>)}</tr>
          </tbody>
        </table>
      </div>
      {item.baseline?.source === "original_session" && <p className="te-daily-note">基线取自历史原会话。候选可能合并原会话的多轮要求，轮次和用量仅供对照。</p>}
    </div>)}
  </article>;
}

const summaryLabels: [Category, string, string][] = [
  ["regressed", "改动后退步", "基线满足 → 候选未满足"],
  ["unresolved", "仍未解决", "基线与候选均未满足"],
  ["retained", "两侧持续满足", "基线与候选均满足"],
  ["improved", "改动后补齐", "基线未满足 → 候选满足"],
];

function ReplaySummary({ report }: { report: Report }) {
  const byRun = new Map(report.replays.map(run => [run.run_id, run]));
  return <section id="daily-summary">
    <h2><span>03</span> AI 回放结论</h2>
    <p className="te-daily-note">按同一份验收清单对照基线与候选；基线可能是上一版 Skill，也可能是历史原会话。单例只说明该用例两侧的表现。</p>
    {!report.replays.length ? <p className="te-daily-empty">这两天没有证据完整的已完成回放。</p>
      : !report.summary ? <p className="te-daily-empty">本期没有保存 AI 总结，可直接查看下方的回放对照。</p>
          : <div className="te-daily-summary">{summaryLabels.map(([category, label, legend]) => {
            const groups = report.summary!.groups[category];
            if (category === "improved" && !groups.length) return null;
            return <article key={category} data-category={category}>
              <h3>{label} <span className="te-daily-tag">{groups.length} 项</span></h3>
              <p className="te-daily-note">{legend}</p>
              {groups.length > 0 && <details><summary>展开结论</summary>
                {groups.map((group, i) => <div key={i} className="te-daily-finding">
                <strong>{group.title}</strong>
                {category === "retained" && <span className="te-daily-note"> · {group.case_count > 1
                  ? `${group.case_count} 个独立用例均满足` : "仅在单个用例验证"}</span>}
                <p>{group.finding}</p>
                <details><summary>查看验收证据 · {group.evidence.length} 条</summary>
                  {group.evidence.map((proof, j) => {
                    const run = byRun.get(proof.run_id);
                    const item = run?.cases.find(value => value.case_id === proof.case_id);
                    const versions = Object.entries(run?.baseline_versions || {})
                      .map(([name, version]) => `${name} v${version}`).join("、");
                    const before = item?.baseline?.source === "original_session" ? "原会话" : versions || "基线";
                    const after = run?.members.map(m => `${m.skill_name}${m.revision != null ? ` r${m.revision}` : ""}`).join("、");
                    return <div className="te-daily-proof" key={j}>
                      <a href={`#case-${proof.run_id}:${proof.case_id}`}>{proof.case} · 回放对照 ↘</a>
                      <p className="te-daily-note">验收要求：{proof.requirement}</p>
                      <p><b>{before}：</b>{proof.before}</p>
                      <p><b>{after || "候选"}：</b>{proof.after}</p>
                    </div>;
                  })}
                </details>
                </div>)}
              </details>}
            </article>;
          })}</div>}
  </section>;
}

export function ReportDocument({ report }: { report: Report }) {
  const published = report.events.filter(item => item.kind === "published");
  const candidates = report.events.filter(item => item.kind === "candidate");
  return <article className="te-daily">
    <header className="te-daily-cover">
      <div className="te-daily-kicker">TE · SKILL EVOLUTION <span>{report.tenant_id}</span></div>
      <h1>进化日报</h1>
      <p>{report.day} 日报 · {fmtDate(report.start)} 至 {fmtDate(report.end)}（北京时间）</p>
      <p className="te-daily-lead">{published.length} 个发布版本 · {candidates.length} 个归并后候选 · {report.replays.length} 个回放对照</p>
      <nav aria-label="日报目录"><a href="#daily-skills">01 Skill 改动简报</a><a href="#daily-experiences">02 经验摘要</a>
        <a href="#daily-summary">03 AI 回放结论</a><a href="#daily-replays">04 回放对照</a></nav>
    </header>
    <SkillBrief report={report} />
    <ExperienceBrief report={report} />
    <ReplaySummary report={report} />
    <section id="daily-replays">
      <h2><span>04</span> 回放会话对照</h2>
      <p className="te-daily-note">按完成时间统计：{fmtDate(report.replay_start)} 至 {fmtDate(report.end)}。— 表示指标没有记录。</p>
      {!report.replays.length && <p className="te-daily-empty">这个窗口没有证据完整的已完成回放。</p>}
      {report.replays.length > 0 && <details><summary>展开 {report.replays.length} 个回放的左右对照</summary>
        {report.replays.map(run => <ReplayResult key={run.run_id} run={run} />)}
      </details>}
    </section>
  </article>;
}

export function reportHTML(markup: string) {
  return `<!-- Generated by Trae Work -->\n<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>进化日报</title><style>${reportCss}\nbody{margin:0;background:#eff2ee;padding:clamp(8px,4vw,48px)}</style></head><body>${markup}</body></html>`;
}

export default function DailyEvolutionReportView({ tenantId }: { tenantId: string }) {
  const [day, setDay] = useState(initialDay);
  const [reload, setReload] = useState(0);
  const [exportError, setExportError] = useState("");
  const documentRef = useRef<HTMLDivElement>(null);
  const [result, setResult] = useState<{ key: string; data?: Report | null; error?: string }>();
  const yesterday = shiftDay(dayFormatter.format(new Date()), -1);
  const key = `${tenantId}:${day}:${reload}`;
  const data = result?.key === key ? result.data : undefined;
  const error = result?.key === key ? result.error : undefined;
  useEffect(() => {
    const abort = new AbortController();
    loadReport(tenantId, day, abort.signal).then(data => {
      if (!abort.signal.aborted) setResult({ key, data });
    }).catch(error => {
      if (!abort.signal.aborted) setResult({ key, error: error instanceof Error ? error.message : "加载失败" });
    });
    return () => abort.abort();
  }, [tenantId, day, key]);
  function selectDay(value: string) {
    if (!value || value < MIN_DAY || value > yesterday) return;
    const url = new URL(window.location.href);
    url.searchParams.set("report_day", value);
    window.history.replaceState(null, "", url.toString());
    setDay(value); setExportError("");
  }
  function download() {
    if (!data || !documentRef.current) return;
    setExportError("");
    try {
      const href = URL.createObjectURL(new Blob([reportHTML(documentRef.current.innerHTML)], { type: "text/html;charset=utf-8" }));
      const anchor = document.createElement("a");
      anchor.href = href;
      anchor.download = `进化日报-${data.tenant_id}-${data.day}.html`;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(href), 1000);
    } catch { setExportError("HTML 导出失败，请重试。"); }
  }
  return <div className="workspace-page report-page">
    <WorkspaceHero icon={CalendarDays} tone="sage" label="EVOLUTION BRIEF" title="Skill 改动与验证"
      description="北京时间每天 23:00 生成，默认显示昨天的日报。" />
    <div className="workspace-tools workspace-panel px-4 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor="evolution-report-day" className="text-sm font-medium">日报日期</label>
        <Button variant="outline" size="icon" aria-label="前一天" disabled={day <= MIN_DAY} onClick={() => selectDay(shiftDay(day, -1))}><ArrowLeft /></Button>
        <Input id="evolution-report-day" className="w-37" type="date" min={MIN_DAY} max={yesterday} value={day} onChange={e => selectDay(e.target.value)} />
        <Button variant="outline" size="icon" aria-label="后一天" disabled={day >= yesterday} onClick={() => selectDay(shiftDay(day, 1))}><ArrowRight /></Button>
        <Button variant="ghost" onClick={() => selectDay(yesterday)} disabled={day === yesterday}>昨天</Button>
      </div>
      <div className="flex items-center gap-2">
        <Button size="sm" variant="outline" onClick={() => setReload(n => n + 1)}><RefreshCw />刷新</Button>
        <Button size="sm" onClick={download} disabled={!data}>
          <Download />导出 HTML
        </Button>
      </div>
    </div>
    {(error || exportError) && <p role="alert" className="rounded-lg border p-4 text-sm">{error ? `日报加载失败：${error}` : exportError}</p>}
    {data === undefined && !error && <p role="status" className="rounded-lg border p-4 text-sm text-muted-foreground">正在读取日报…</p>}
    {data === null && <p className="rounded-lg border p-4 text-sm text-muted-foreground">这一天没有已保存的日报。</p>}
    {data && <div ref={documentRef}><ReportDocument report={data} /></div>}
  </div>;
}
