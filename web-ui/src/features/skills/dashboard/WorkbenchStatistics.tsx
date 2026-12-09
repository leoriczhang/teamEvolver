import { Activity, ArrowLeft, ArrowRight, ArrowUpRight, ChartNoAxesColumn, X } from "lucide-react";
import { Dialog } from "radix-ui";
import { useEffect, useState, type ReactNode } from "react";

import { api } from "@/api/client";
import { maSessionUrl } from "@/components/maSessionLink";
import type { Navigate } from "@/consoleNavigation";
import "./workbenchStatistics.css";

const endpoint = "/api/workbench/statistics";
const zone = "Asia/Shanghai";
const cnDate = new Intl.DateTimeFormat("sv-SE", { timeZone: zone });
const cnTime = new Intl.DateTimeFormat("zh-CN", {
  timeZone: zone, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
});
const number = new Intl.NumberFormat("zh-CN");
const buckets = [
  ["both", "两条都进入"], ["skill_only", "仅进化"], ["experience_only", "仅提炼"],
  ["neither", "确认均未进入"], ["unknown", "待判定 / 缺记录"],
] as const;
const sessionMetrics = [["total", "已采集新增会话"], ["skill", "进入 Skill 进化"],
  ["experience", "进入经验提炼"], ["retained", "有沉淀的会话"]] as const;
const outputMetrics = [["candidate", "新建 Skill 候选"], ["experience", "新增 / 更新经验主题"], ["published", "正式发布"]] as const;
const usageNames = { skill: "Skill 调用", experience: "经验正文读取" };
const jobLabels: Record<string, string> = {
  queued: "排队中", running: "运行中", retry_wait: "待重试", waiting_external: "等待外部结果",
  reconciling: "核对中", succeeded: "已处理", failed: "失败", cancelled: "已取消", recorded: "已纳入",
};
const outcomeLabels: Record<string, string> = { no_new_experience: "无新增经验", already_staged: "已并入候选",
  extraction_failed: "提炼失败", no_current_skill_sessions: "来源版本不符" };
type Bucket = typeof buckets[number][0];
type UsageKind = keyof typeof usageNames;
type SessionMetrics = Record<typeof sessionMetrics[number][0] | "no_output" | "unverified_output", number>;
type OutputMetrics = Record<typeof outputMetrics[number][0], number | null>;
type Totals = { events: number | null; sessions: number | null };
type Day = {
  day: string; sessions: (SessionMetrics & { groups: Record<Bucket, number> }) | null;
  usage: Partial<Record<UsageKind, Totals>>; outputs: OutputMetrics;
};
type Overview = {
  days: Day[]; session_totals: SessionMetrics; usage_totals: Record<UsageKind, Totals>;
  output_totals: OutputMetrics; sources: { connection_id: string; name: string; last_collected_at?: string }[];
  latest_sync?: string; usage_indexed_at?: string; updated_at: string;
};
type Detail = {
  view: "sessions" | "usage" | "ranking" | "outputs"; metric: string; title: string; day?: string;
  asset?: string; assetConnection?: string;
};
type Item = {
  asset_key?: string; asset_id?: string; label?: string; skill_name?: string; connection_id?: string | null;
  source_count?: number;
  events?: number; sessions?: number; session_id?: string; source_id?: string; source_session_id?: string;
  title?: string; started_at?: string; synchronized_at?: string; occurred_at?: string; happened_at?: string;
  topic_path?: string | null;
  candidate_id?: string; version?: number; skill_status?: string; experience_status?: string;
  skill_outcome?: string; experience_outcome?: string; retained?: boolean; excluded_by_filter?: boolean;
  no_output?: boolean; unverified_output?: boolean;
  archive_status?: string; event_id?: string; receipt_id?: string;
};
type List = { items: Item[]; has_more: boolean; trend?: { day: string; events: number; sessions: number }[] };

function dateLabel(value?: string) { return value ? cnTime.format(new Date(value)) : "未记录"; }
function display(value?: number | null) { return value == null ? "—" : number.format(value); }
function span(period: number) {
  const end = cnDate.format(new Date());
  const start = new Date(`${end}T00:00:00+08:00`).getTime() - (period - 1) * 86400000;
  return { start: cnDate.format(start), end };
}

function useData<T>(url: string, refresh: number) {
  const [state, setState] = useState<{ url: string; refresh: number; value?: T; error?: boolean }>();
  useEffect(() => {
    if (!url) return;
    const abort = new AbortController();
    api<T>(url, { signal: abort.signal }).then(
      value => { if (!abort.signal.aborted) setState({ url, refresh, value }); },
      () => { if (!abort.signal.aborted) setState({ url, refresh, error: true }); },
    );
    return () => abort.abort();
  }, [url, refresh]);
  return state?.url === url && state.refresh === refresh ? state : undefined;
}

export default function WorkbenchStatistics({ refresh, navigate }: { refresh: number; navigate: Navigate }) {
  const [period, setPeriod] = useState(7);
  const [custom, setCustom] = useState(span(7));
  const [connection, setConnection] = useState("");
  const [usage, setUsage] = useState<UsageKind>("skill");
  const [order, setOrder] = useState<"events" | "sessions">("events");
  const [day, setDay] = useState("");
  const [detail, setDetail] = useState<Detail>();
  const [page, setPage] = useState(0);
  const [retry, setRetry] = useState(0);
  const range = period ? span(period) : custom;
  const valid = !!range.start && !!range.end && range.start <= range.end && range.end <= span(1).end
    && new Date(range.end).getTime() - new Date(range.start).getTime() < 366 * 86400000;
  const selectedDay = day >= range.start && day <= range.end ? day : "";
  const filter = new URLSearchParams({ ...range, connection }).toString();
  const tick = refresh + retry;
  const summary = useData<Overview>(valid ? `${endpoint}?${filter}` : "", tick);
  const data = Array.isArray(summary?.value?.days) ? summary.value : undefined;
  const rank = useData<List>(data
    ? `${endpoint}/details?${filter}&view=ranking&metric=${usage}&order=${order}&limit=5${selectedDay ? `&day=${selectedDay}` : ""}`
    : "", tick);
  const detailQuery = detail && new URLSearchParams({
    view: detail.view, metric: detail.metric, order, asset: detail.asset || "",
    asset_connection: detail.assetConnection || "", offset: String(page * 12), limit: "12",
    ...(detail.day ? { day: detail.day } : {}),
  });
  const listing = useData<List>(valid && detailQuery ? `${endpoint}/details?${filter}&${detailQuery}` : "", tick);
  const connectionLabel = (id?: string | null) => data?.sources.find(source => source.connection_id === id)?.name || id || undefined;
  const usageSource = (item: Item) => (item.source_count || 0) > 1
    ? `${display(item.source_count)} 个来源` : connectionLabel(item.connection_id);
  const open = (next: Detail) => { setPage(0); setDetail(next); };
  const openSession = (metric: string, title: string, date?: string) => open({ view: "sessions", metric, title, day: date });
  const openUsage = (kind: UsageKind, date?: string) => open({
    view: "usage", metric: kind, title: usageNames[kind], day: date,
  });
  const openAsset = (item: Item, kind: UsageKind, date?: string) => open({
    view: "usage", metric: kind, title: item.label || usageNames[kind], day: date,
    asset: item.asset_key, assetConnection: kind === "experience" ? item.connection_id || undefined : undefined,
  });
  const selected = data?.days.find(item => item.day === selectedDay);
  const maxSessions = Math.max(1, ...(data?.days.map(item => item.sessions?.total || 0) || []));
  const maxUsage = Math.max(1, ...(data?.days.map(item => item.usage[usage]?.events || 0) || []));
  const source = data?.sources.find(item => item.connection_id === connection);

  return <section className="te-stats" aria-label="租户统计">
    <header className="te-stats-header">
      <div><div className="te-stats-kicker"><Activity size={14} /> 租户概览</div>
        <h2>会话、进化与使用</h2><p>每天的会话去了哪里，上线后又有多少次被使用。</p></div>
      <div className="te-stats-controls">
        <div className="te-stats-segment" aria-label="统计时间范围">
          {([[1, "今日"], [7, "近 7 日"], [30, "近 30 日"], [0, "自选"]] as const).map(([value, label]) =>
            <button type="button" key={value} aria-pressed={period === value} onClick={() => {
              setPeriod(value); setDay(""); setDetail(undefined);
            }}>{label}</button>)}
        </div>
        <select aria-label="统计连接" value={connection} onChange={event => {
          setConnection(event.target.value); setDay(""); setDetail(undefined);
        }}>
          <option value="">全部来源</option>
          {connection && !source && <option value={connection}>{connection}</option>}
          {(data?.sources || []).map(item =>
            <option key={item.connection_id} value={item.connection_id}>{item.name || item.connection_id}</option>)}
        </select>
        {!period && <div className="te-stats-dates">
          <input type="date" aria-label="开始日期" value={custom.start} max={custom.end || span(1).end}
            onChange={event => { setCustom({ ...custom, start: event.target.value }); setDetail(undefined); }} />
          <span>至</span>
          <input type="date" aria-label="结束日期" value={custom.end} min={custom.start} max={span(1).end}
            onChange={event => { setCustom({ ...custom, end: event.target.value }); setDetail(undefined); }} />
        </div>}
      </div>
    </header>
    <div className="te-stats-meta">
      <span>北京时间{range.end === span(1).end ? " · 今日尚未结束" : ""}</span>
      {data?.latest_sync && <span>所选会话最近入库 {dateLabel(data.latest_sync)}</span>}
      {source?.last_collected_at && <span>该连接最近采集 {dateLabel(source.last_collected_at)}</span>}
      {data?.usage_indexed_at && <span>使用记录最近更新 {dateLabel(data.usage_indexed_at)}</span>}
    </div>
    {!valid ? <p className="te-stats-state" role="status">请选择不超过 366 天且不晚于今天的日期范围。</p>
      : summary && !data ? <p className="te-stats-state" role="alert">暂时无法读取统计。<button type="button" onClick={() => setRetry(value => value + 1)}>重试</button></p>
      : !data ? <p className="te-stats-state" role="status">正在读取统计…</p>
      : <>
        <div className="te-stats-metrics">
          {sessionMetrics.map(([key, label]) => <Metric key={key} label={label} value={data.session_totals[key]}
            note={key === "retained" ? "有候选改动或正文变更凭证" : undefined}
            onClick={() => openSession(key, label)} />)}
          {(["skill", "experience"] as const).map(kind => <Metric key={kind} label={usageNames[kind]}
            value={data.usage_totals[kind].events} note={data.usage_totals[kind].sessions == null
              ? "所选范围没有可核验的事件" : `覆盖 ${display(data.usage_totals[kind].sessions)} 个会话`}
            onClick={() => openUsage(kind)} />)}
        </div>
        <div className="te-stats-grid">
          <article className="te-stats-panel">
            <PanelTitle title="会话去向" subtitle="按来源会话发生日" />
            <div className="te-stats-chart" role="group" aria-label="每日会话去向">
              {data.days.map(item => <ChartDay key={item.day} item={item.day} count={item.sessions?.total}
                composition={item.sessions ? buckets.map(([key, title]) => `${title} ${item.sessions?.groups[key]}`).join(" · ") : undefined}
                ratio={(item.sessions?.total || 0) / maxSessions} onClick={() => openSession("total", "当天会话", item.day)}>
                {buckets.map(([key]) => item.sessions?.groups[key]
                  ? <i key={key} className={`te-stats-${key}`} style={{ flexGrow: item.sessions.groups[key] }} /> : null)}
              </ChartDay>)}
            </div>
            <div className="te-stats-legend">
              {buckets.map(([key, title]) => <button key={key} type="button" onClick={() => openSession(key, title)}>
                <i className={`te-stats-${key}`} />{title}
                <strong>{display(data.days.reduce((sum, item) => sum + (item.sessions?.groups[key] || 0), 0))}</strong>
              </button>)}
            </div>
            <div className="te-stats-legend">
              <button className="te-stats-text" type="button" onClick={() => openSession("no_output", "已处理，确认无新增沉淀")}>
                已处理，确认无新增沉淀 {display(data.session_totals.no_output)} <ArrowUpRight size={13} />
              </button>
              <button className="te-stats-text" type="button" onClick={() => openSession("unverified_output", "已处理，沉淀待核对")}>
                已处理，沉淀待核对 {display(data.session_totals.unverified_output)} <ArrowUpRight size={13} />
              </button>
            </div>
            <p className="te-stats-caption">只显示已采集会话。两条流程的结果未确认时，该会话归入「待判定 / 缺记录」。</p>
          </article>
          <article className="te-stats-panel">
            <PanelTitle title="业务复用" subtitle="按成功事件发生日">
              <div className="te-stats-segment" aria-label="使用指标">
                <button type="button" aria-pressed={usage === "skill"} onClick={() => setUsage("skill")}>Skill</button>
                <button type="button" aria-pressed={usage === "experience"} onClick={() => setUsage("experience")}>经验</button>
              </div>
            </PanelTitle>
            <div className="te-stats-chart te-stats-usage-chart" role="group" aria-label={`${usageNames[usage]}趋势`}>
              {data.days.map(item => <ChartDay key={item.day} item={item.day} count={item.usage[usage]?.events}
                active={selectedDay === item.day} ratio={(item.usage[usage]?.events || 0) / maxUsage}
                onClick={() => setDay(previous => previous === item.day ? "" : item.day)}><i /></ChartDay>)}
            </div>
            <div className="te-stats-rank-label">
              <strong>{selectedDay ? `${selectedDay.slice(5)} 排名` : "区间排名"}</strong>
              {selectedDay && <button type="button" onClick={() => setDay("")}>恢复区间</button>}
              {selected && <button type="button" onClick={() => openUsage(usage, selected.day)}>当天事件</button>}
              <select aria-label="排名方式" value={order} onChange={event => setOrder(event.target.value as typeof order)}>
                <option value="events">事件次数</option><option value="sessions">覆盖会话</option>
              </select>
            </div>
            {rank?.value?.items.length ? <ol className="te-stats-ranking">
              {rank.value.items.map((item, index) => <li key={`${item.connection_id}:${item.asset_key}`}>
                <button type="button" onClick={() => openAsset(item, usage, selectedDay)}>
                  <span>{String(index + 1).padStart(2, "0")}</span>
                  <span>{item.label}<small>{usage === "experience" && `${item.skill_name} · `}{usageSource(item)}</small></span>
                  <strong>{display(item[order])}</strong><ArrowUpRight size={13} />
                </button>
              </li>)}
            </ol> : <p className="te-stats-caption" role="status">{rank?.error ? "暂时无法读取排名。"
              : rank ? "所选范围没有可核验的使用事件。" : "正在读取排名…"}</p>}
            {rank?.value?.has_more && <button className="te-stats-text" type="button" onClick={() =>
              open({ view: "ranking", metric: usage, title: `${usageNames[usage]}完整排名`, day: selectedDay })}>查看完整榜单 <ArrowRight size={14} /></button>}
            <p className="te-stats-caption">使用统计目前仅覆盖 MA 可核验的调用和正文读取。空白日期表示证据不足。</p>
          </article>
        </div>
        <div className="te-stats-outputs">
          <PanelTitle title="进化产出" subtitle="按候选形成、经验写入和实际发布日期" />
          {outputMetrics.map(([key, label]) => <Metric key={key} label={label} value={data.output_totals[key]}
            note={key === "experience" ? data.output_totals.experience == null
              ? "所选范围暂无可核验的正文变更" : "仅统计有正文变更凭证的主题" : undefined}
            onClick={() => open({ view: "outputs", metric: key, title: label })} />)}
        </div>
      </>}
    <Dialog.Root open={!!detail} onOpenChange={value => { if (!value) setDetail(undefined); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="te-stats-overlay" />
        <Dialog.Content className="te-stats-dialog">
          <header><div><Dialog.Title>{detail?.title}</Dialog.Title>
            <Dialog.Description>{detail?.day || `${range.start} 至 ${range.end}`} · 北京时间</Dialog.Description></div>
            <Dialog.Close aria-label="关闭统计明细"><X size={18} /></Dialog.Close></header>
          <div className="te-stats-rows">
            {!!listing?.value?.trend?.length && <div className="te-stats-trend" aria-label="该项每日使用">
              <strong>该项每日使用</strong>
              {listing.value.trend.map(item => <button type="button" key={item.day}
                aria-pressed={detail?.day === item.day} onClick={() => {
                  if (detail) open({ ...detail, day: detail.day === item.day ? undefined : item.day });
                }}>{item.day.slice(5)} · {display(item.events)} 次 / {display(item.sessions)} 会话</button>)}
            </div>}
            {listing?.value?.items.length ? listing.value.items.map((item, index) =>
              <DetailRow key={`${item.session_id || item.candidate_id || item.asset_key}:${item.event_id || item.asset_id || index}`}
                item={item} view={detail?.view} navigate={navigate}
                openAsset={() => openAsset(item, detail?.metric === "experience" ? "experience" : "skill", detail?.day)}
                connection={usageSource(item)} />)
              : <p className="te-stats-state" role="status">{listing?.error ? "无法读取统计明细。"
                : listing ? "没有可核对的记录。" : "正在读取统计明细…"}</p>}
          </div>
          {(page > 0 || listing?.value?.has_more) && <footer>
            <button type="button" disabled={!page} onClick={() => setPage(current => current - 1)}><ArrowLeft size={14} /> 上一页</button>
            <span>第 {page + 1} 页</span>
            <button type="button" disabled={!listing?.value?.has_more} onClick={() => setPage(current => current + 1)}>下一页 <ArrowRight size={14} /></button>
          </footer>}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  </section>;
}

function Metric({ label, value, note, onClick }: { label: string; value?: number | null; note?: string; onClick: () => void }) {
  return <button type="button" className="te-stats-metric" onClick={onClick}>
    <span>{label} <ArrowUpRight size={13} /></span><strong>{display(value)}</strong>{note && <small>{note}</small>}
  </button>;
}

function PanelTitle({ title, subtitle, children }: { title: string; subtitle: string; children?: ReactNode }) {
  return <header className="te-stats-panel-title"><div><h3>{title}</h3><p>{subtitle}</p></div>{children}</header>;
}

function ChartDay({ item, count, ratio, active, composition, onClick, children }: {
  item: string; count?: number | null; ratio: number; active?: boolean; composition?: string;
  onClick: () => void; children: ReactNode;
}) {
  const name = `${item}：${count == null ? "无可核对记录" : `${display(count)} 条`}`;
  return <button type="button" aria-label={name} title={composition ? `${name} · ${composition}` : name} data-active={active || undefined}
    onClick={onClick} className="te-stats-day">
    <span className="te-stats-day-track">{count == null ? <i className="te-stats-unobserved" />
      : <span className="te-stats-day-fill" style={{ height: `${Math.max(2, ratio * 92)}%` }}>{children}</span>}</span>
    <span>{item.slice(5).replace("-", "/")}</span>
  </button>;
}

function DetailRow({ item, view, navigate, openAsset, connection }: {
  item: Item; view?: Detail["view"]; navigate: Navigate; openAsset: () => void; connection?: string;
}) {
  const ark = maSessionUrl(item.source_id || item.source_session_id);
  const archive = item.session_id && `?${new URLSearchParams({
    ...Object.fromEntries(new URLSearchParams(window.location.search)), view: "dashboard", session_ref: item.session_id,
  })}`;
  const state = (status?: string, outcome?: string) =>
    (outcome && outcomeLabels[outcome]) || (status && jobLabels[status]) || (item.excluded_by_filter ? "未进入" : "待确认");
  const received = item.synchronized_at ? `入库 ${dateLabel(item.synchronized_at)}`
    : item.archive_status === "failed" ? "入库处理失败" : "已采集，尚未归档";
  return <div className="te-stats-row">
    <div>
      <strong>{item.title || item.label || item.session_id || "会话"}</strong>
      {view === "sessions" ? <>
        <small>发生 {dateLabel(item.started_at)} · {received}</small>
        <small>Skill 进化：{state(item.skill_status, item.skill_outcome)} · 经验：{state(item.experience_status, item.experience_outcome)}
          {item.retained ? " · 有沉淀" : item.no_output ? " · 确认无新增沉淀" : item.unverified_output ? " · 缺逐条产出凭证" : ""}</small>
      </> : view === "usage" ? <>
        <small>{item.skill_name}{connection && ` · ${connection}`} · {item.version ? `v${item.version}` : "版本未确认"} · {dateLabel(item.occurred_at)}</small>
        <small className="te-stats-event">调用 {item.event_id} · 回执 {item.receipt_id}</small>
      </> : view === "outputs" ? <>
        <small>{item.skill_name} · {dateLabel(item.happened_at)}{item.version ? ` · v${item.version}` : ""}</small>
        {item.topic_path && <small>{item.topic_path}</small>}
      </>
        : <small>{item.skill_name}{connection && ` · ${connection}`} · {display(item.events)} 次 · {display(item.sessions)} 会话</small>}
    </div>
    <div className="te-stats-links">
      {view === "ranking" && <button type="button" onClick={openAsset}>事件明细 <ArrowUpRight size={13} /></button>}
      {item.candidate_id && <button type="button" onClick={() => navigate(item.version ? "publications" : "candidates", {
        candidate: item.candidate_id,
      })}>查看候选 <ArrowUpRight size={13} /></button>}
      {archive && <a href={archive}>TE 归档 <ArrowUpRight size={13} /></a>}
      {ark && <a href={ark} target="_blank" rel="noreferrer">方舟会话 <ArrowUpRight size={13} /></a>}
    </div>
  </div>;
}
