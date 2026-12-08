import { ArrowLeft, ArrowRight, CalendarDays, Download, RefreshCw } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api } from "@/api/client";
import { maSessionUrl } from "@/components/maSessionLink";
import { WorkspaceHero } from "@/components/WorkspaceSections";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { ReplaySide } from "@/features/replay/api/client";
import { runSkillCommand } from "./api/skillJobs";
import "./dailyReport.css";
import reportCss from "./dailyReport.css?raw";

type Source = { session_id: string; native_session_id?: string; title?: string; business_time?: string; ingested_at?: string };
type Changes = { rationale: string; edit_summary: string; file_count: number;
  files: { path: string; status: string; reason: string; excerpt: string[] }[] };
type Activity = {
  candidate_id: string; seq: number; revision: number; skill_name: string; created_at: string;
  kind: "created" | "revised" | "verdict" | "validation_blocked" | "published";
  prompt_changes?: Changes | null; sources?: Source[]; previous_revision?: number; base_version?: number;
  verdict?: string; validation_method?: string; published_version?: number; reason?: string;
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
  run_ids: string[];
  groups: Record<Category, { title: string; finding: string; case_count: number;
    evidence: { run_id: string; case_id: string; case: string; requirement: string; before: string; after: string }[] }[]>;
};
type BriefChange = { event_key: string; skill: string; path: string; action: string; text: string };
type BriefExperience = { event_key: string; skill: string; path: string; text: string | null };
type Brief = {
  event_keys: string[];
  changes: BriefChange[];
  experiences: BriefExperience[];
  unavailable: ("changes" | "experiences")[];
  historical_incomplete: boolean;
};
type Report = {
  day: string; tenant_id: string; activity_count: number; events: Activity[]; replays: Replay[];
  summary?: Summary; summaryError?: boolean;
  brief?: Brief; briefError?: boolean;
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
const labels = { created: "新建候选", revised: "修订候选", verdict: "验证结果",
  validation_blocked: "验证未启动", published: "已发布" };
const verdicts: Record<string, string> = { accept: "通过", reject: "未通过", inconclusive: "证据不足", not_run: "未运行" };
const methods: Record<string, string> = { experience_only: "经验检查", experience_review: "经验审阅",
  candidate_execution: "候选单跑", full_ab: "双分支 A/B", historical_reevaluation: "历史重评" };
const fileStates: Record<string, string> = { added: "新增", deleted: "删除", modified: "修改" };
const eventKey = (item: Activity) => `${item.candidate_id}:${item.seq}`;
const isChange = (item: Activity) => item.kind === "created" || item.kind === "revised" || item.kind === "published";

function shiftDay(day: string, delta: number) {
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + delta);
  return date.toISOString().slice(0, 10);
}

function initialDay() {
  const today = dayFormatter.format(new Date());
  const day = new URLSearchParams(window.location.search).get("report_day") || "";
  return /^\d{4}-\d{2}-\d{2}$/.test(day) && day >= MIN_DAY && day <= today
    && Number.isFinite(Date.parse(day)) && shiftDay(day, 0) === day ? day : today;
}

async function loadReport(tenantId: string, day: string, signal: AbortSignal): Promise<Report> {
  async function get<T>(section: string, limit: number, offset: number) {
    const query = new URLSearchParams({ day, section, limit: String(limit), offset: String(offset) });
    const value = await api<T & { tenant_id: string; day: string }>(`/api/skill-evolution/daily-report?${query}`, { signal });
    if (value.tenant_id !== tenantId || value.day !== day) throw new Error("日报与当前租户或日期不匹配。");
    return value;
  }
  async function changes() {
    const first = await get<Report>("brief", 50, 0);
    const entries = [...first.events];
    for (let offset = 50; offset < first.activity_count; offset += 50) {
      entries.push(...(await get<Report>("brief", 50, offset)).events);
    }
    return { ...first, events: [...new Map(entries.map(item => [`${item.candidate_id}:${item.seq}`, item])).values()] };
  }
  async function replays() {
    const runs = new Map<string, Replay>();
    for (let offset = 0; ; offset += 10) {
      const page = await get<{ replays?: Replay[]; has_more?: boolean }>("replays", 10, offset);
      for (const run of page.replays || []) runs.set(run.run_id, run);
      if (!page.has_more) return [...runs.values()];
    }
  }
  const [brief, runs] = await Promise.all([changes(), replays()]);
  return { ...brief, replays: runs };
}

function SessionLink({ id, label }: { id?: string; label?: string }) {
  const href = maSessionUrl(id);
  return href ? <a href={href} target="_blank" rel="noopener noreferrer">{label || id} ↗</a> : <span>{label || id || "未记录会话"}</span>;
}

function Revision({ item, showDiff = true }: { item: Activity; showDiff?: boolean }) {
  const changes = item.prompt_changes;
  return <div className="te-daily-revision">
    <div className="te-daily-row">
      <strong>{item.previous_revision ? `r${item.previous_revision} → r${item.revision}` : `候选 r${item.revision}`}</strong>
      <span className="te-daily-tag" data-state={item.kind}>{labels[item.kind]}{item.published_version ? ` · v${item.published_version}` : ""}</span>
      <time dateTime={item.created_at}>{fmtDate(item.created_at)}</time>
    </div>
    {item.kind === "verdict" && <p>{methods[item.validation_method || ""] || "验证方式未记录"} · {verdicts[item.verdict || ""] || "结论未记录"}</p>}
    {item.reason && <p>{item.reason}</p>}
    {item.historical_replay && item.kind === "published" && <p>发布快照来自候选 r{item.historical_replay.candidate_revision}，
      回放验收 {item.historical_replay.checklist_passed}/{item.historical_replay.checklist_total}。</p>}
    {showDiff && (changes ? <>
      <p className="te-daily-note">{item.previous_revision ? "与上一候选修订逐文件对比"
        : item.base_version ? `相对记录的基线（Skill v${item.base_version}）${item.kind === "published" ? "" : "；未留存上一候选修订的直接对比"}`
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
    </> : <p className="te-daily-note">这次记录没有可核对的文件差异。</p>)}
    {showDiff && (item.sources?.length ? <details open>
      <summary>来源会话 · {item.sources.length} 条</summary>
      <ul className="te-daily-sources">{item.sources.map(source => <li key={source.session_id}>
        <SessionLink id={source.native_session_id || source.session_id} label={source.title || source.native_session_id || source.session_id} />
        <small>发生 {fmtDate(source.business_time)} · 入库 {fmtDate(source.ingested_at)}</small>
      </li>)}</ul>
    </details> : <p className="te-daily-note">该修订未留存可核对的来源会话。</p>)}
  </div>;
}

function BriefStatus({ report, kind, empty }: { report: Report; kind: "changes" | "experiences"; empty: string }) {
  if (!report.events.some(isChange)) return <p className="te-daily-empty">{empty}</p>;
  if (report.briefError || report.brief?.unavailable.includes(kind)) {
    return <p className="te-daily-empty">部分摘要暂未生成。可查看版本与来源。</p>;
  }
  if (!report.brief) return <p className="te-daily-empty" role="status">正在生成摘要…</p>;
  if (report.brief.historical_incomplete) {
    return <p className="te-daily-empty">部分历史修订未留存完整差异，仅展示能核对的内容。</p>;
  }
  return report.brief[kind].length ? null : <p className="te-daily-empty">{empty}</p>;
}

function SkillBrief({ report, skills }: { report: Report; skills: Map<string, Activity[]> }) {
  const changes = new Map<string, BriefChange[]>();
  for (const change of report.brief?.changes || []) {
    const entries = changes.get(change.skill) || [];
    entries.push(change);
    changes.set(change.skill, entries);
  }
  return <section id="daily-skills">
    <h2><span>01</span> Skill 改动简报</h2>
    <p className="te-daily-note">只列对使用方式、工作步骤或验收有明显影响的改动。</p>
    {skills.size ? <BriefStatus report={report} kind="changes" empty="这个窗口未发现需要列出的 Skill 大改动。" />
      : <p className="te-daily-empty">这个窗口没有记录到候选修订、验证或发布活动。</p>}
    {[...changes].map(([name, entries]) => <article className="te-daily-card" key={name}>
      <h3>{name}</h3>
      <ul className="te-daily-brief-list">{entries.map((entry, index) =>
        <li key={`${entry.event_key}:${index}`}>
          <span className="te-daily-tag" data-action={entry.action}>{fileStates[entry.action]}</span>
          <div>{entry.text} <a className="te-daily-note" href={`#daily-event-${entry.event_key}`}>来源 ↘</a></div>
        </li>)}</ul>
    </article>)}
    {skills.size > 0 && <details className="te-daily-evidence">
      <summary>查看版本与来源 · {skills.size} 个 Skill</summary>
      {[...skills].map(([name, entries]) => <article className="te-daily-card" key={name}>
        <div className="te-daily-row"><h3>{name}</h3><span className="te-daily-note">{entries.length} 条活动</span></div>
        {entries.map(item => <div id={`daily-event-${eventKey(item)}`} key={eventKey(item)}>
          <Revision item={item} showDiff={isChange(item)} />
        </div>)}
      </article>)}
    </details>}
  </section>;
}

function ExperienceBrief({ report }: { report: Report }) {
  return <section id="daily-experiences">
    <h2><span>02</span> 经验摘要</h2>
    <BriefStatus report={report} kind="experiences" empty="这个窗口未记录到新增经验。" />
    <ul className="te-daily-experiences">{(report.brief?.experiences || []).map(note =>
      <li className="te-daily-card" key={`${note.skill}:${note.path}`}>
        <div className="te-daily-row">
          <h3>{note.path.slice(note.path.lastIndexOf("/") + 1, -3)}</h3>
          <span className="te-daily-tag">{note.skill}</span>
          <a className="te-daily-note" href={`#daily-event-${note.event_key}`}>来源 ↘</a>
        </div>
        {note.text ? <p>{note.text}</p> : <p className="te-daily-note">暂无可核对的正文摘要。</p>}
      </li>)}</ul>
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
      : report.summaryError ? <p className="te-daily-empty">AI 总结暂未生成，可以直接查看下方的回放对照。</p>
        : !report.summary ? <p className="te-daily-empty" role="status">AI 正在归纳逐项验收证据…</p>
          : <div className="te-daily-summary">{summaryLabels.map(([category, label, legend]) => {
            const groups = report.summary!.groups[category];
            if (category === "improved" && !groups.length) return null;
            return <article key={category} data-category={category}>
              <h3>{label} <span className="te-daily-tag">{groups.length} 项</span></h3>
              <p className="te-daily-note">{legend}</p>
              {!groups.length && <p>本批回放未发现。</p>}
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
            </article>;
          })}</div>}
  </section>;
}

export function ReportDocument({ report, today }: { report: Report; today: string }) {
  const previous = shiftDay(report.day, -1);
  const skillMap = new Map<string, Activity[]>();
  for (const activity of report.events) {
    const list = skillMap.get(activity.skill_name) || [];
    skillMap.set(activity.skill_name, [...list, activity]);
  }
  const published = report.events.filter(item => item.kind === "published");
  const revisions = report.events.filter(item => item.kind === "created" || item.kind === "revised");
  return <article className="te-daily">
    <header className="te-daily-cover">
      <div className="te-daily-kicker">TE · SKILL EVOLUTION <span>{report.tenant_id}</span></div>
      <h1>进化日报</h1>
      <p>{previous} → {report.day} · 北京时间{report.day === today ? " · 今日尚未结束" : ""}</p>
      <p className="te-daily-lead">窗口内 {skillMap.size} 个 Skill 有活动，{revisions.length} 次候选修订、
        {published.length} 次发布，{report.replays.length} 次回放完成且具备逐项对照证据。</p>
      <nav aria-label="日报目录"><a href="#daily-skills">01 Skill 改动简报</a><a href="#daily-experiences">02 经验摘要</a>
        <a href="#daily-summary">03 AI 回放结论</a><a href="#daily-replays">04 回放对照</a></nav>
    </header>
    <SkillBrief report={report} skills={skillMap} />
    <ExperienceBrief report={report} />
    <ReplaySummary report={report} />
    <section id="daily-replays">
      <h2><span>04</span> 回放会话对照</h2>
      <p className="te-daily-note">按完成时间统计。候选后来更新不影响历史记录。— 表示指标没有记录。</p>
      {!report.replays.length && <p className="te-daily-empty">这个窗口没有证据完整的已完成回放。</p>}
      {report.replays.map(run => <ReplayResult key={run.run_id} run={run} />)}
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
  const [result, setResult] = useState<{ key: string; data?: Report; error?: string }>();
  const today = dayFormatter.format(new Date());
  const yesterday = shiftDay(today, -1);
  const key = `${tenantId}:${day}:${reload}`;
  const data = result?.key === key ? result.data : undefined;
  const error = result?.key === key ? result.error : undefined;
  useEffect(() => {
    const abort = new AbortController();
    function update(patch: Partial<Report>) {
      if (!abort.signal.aborted) setResult(current => current?.key === key && current.data
        ? { key, data: { ...current.data, ...patch } } : current);
    }
    async function summarize<T>(section: string, ids: string[]) {
      return runSkillCommand<T>(`/api/skill-evolution/daily-report/${section}?day=${day}`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(ids), signal: abort.signal,
      });
    }
    loadReport(tenantId, day, abort.signal).then(data => {
      if (abort.signal.aborted) return;
      setResult({ key, data });
      const ids = data.replays.map(run => run.run_id).sort();
      if (ids.length) void summarize<Summary>("summary", ids).then(summary => {
        if (JSON.stringify(summary.run_ids) !== JSON.stringify(ids)) throw new Error("回放快照不一致");
        update({ summary });
      }).catch(() => update({ summaryError: true }));
      const eventKeys = data.events.filter(isChange).map(eventKey).sort();
      if (eventKeys.length) void summarize<Brief>("brief-summary", eventKeys).then(brief => {
        if (JSON.stringify(brief.event_keys) !== JSON.stringify(eventKeys)) throw new Error("修订快照不一致");
        update({ brief });
      }).catch(() => update({ briefError: true }));
    }).catch(error => {
      if (!abort.signal.aborted) setResult({ key, error: error instanceof Error ? error.message : "加载失败" });
    });
    return () => abort.abort();
  }, [tenantId, day, key]);
  function selectDay(value: string) {
    if (!value || value < MIN_DAY || value > today) return;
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
      anchor.download = `进化日报-${data.tenant_id}-${shiftDay(data.day, -1)}至${data.day}.html`;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(href), 1000);
    } catch { setExportError("HTML 导出失败，请重试。"); }
  }
  return <div className="workspace-page report-page">
    <WorkspaceHero icon={CalendarDays} tone="sage" label="EVOLUTION BRIEF" title="今日改动与验证"
      description="按日期核对 Skill 改动、验收结论和来源证据。" />
    <div className="workspace-tools workspace-panel px-4 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor="evolution-report-day" className="text-sm font-medium">日报日期</label>
        <Button variant="outline" size="icon" aria-label="前一天" disabled={day <= MIN_DAY} onClick={() => selectDay(shiftDay(day, -1))}><ArrowLeft /></Button>
        <Input id="evolution-report-day" className="w-37" type="date" min={MIN_DAY} max={today} value={day} onChange={e => selectDay(e.target.value)} />
        <Button variant="outline" size="icon" aria-label="后一天" disabled={day >= today} onClick={() => selectDay(shiftDay(day, 1))}><ArrowRight /></Button>
        <Button variant="ghost" onClick={() => selectDay(yesterday)} disabled={day === yesterday}>昨天</Button>
        <Button variant="ghost" onClick={() => selectDay(today)} disabled={day === today}>今天</Button>
      </div>
      <div className="flex items-center gap-2">
        <Button size="sm" variant="outline" onClick={() => setReload(n => n + 1)}><RefreshCw />刷新</Button>
        <Button size="sm" onClick={download} disabled={!data || (!!data.replays.length && !data.summary && !data.summaryError)
          || (data.events.some(isChange) && !data.brief && !data.briefError)}>
          <Download />导出 HTML
        </Button>
      </div>
    </div>
    {(error || exportError) && <p role="alert" className="rounded-lg border p-4 text-sm">{error ? `日报加载失败：${error}` : exportError}</p>}
    {!data && !error && <p role="status" className="rounded-lg border p-4 text-sm text-muted-foreground">正在加载进化日报…</p>}
    {data && <div ref={documentRef}><ReportDocument report={data} today={today} /></div>}
  </div>;
}
