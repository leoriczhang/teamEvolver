import { ArrowUpRight, ChevronDown, Radio } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { api, getActiveTenantId, tenantHeaders } from "@/api/client";
import { maSessionUrl } from "@/components/maSessionLink";
import { Button } from "@/components/ui/button";

type Checkpoint = {
  id: string; at: string; step: string; subject?: string; outcome?: string; candidate?: string; summary?: string;
  files?: string[]; session_count?: number; notes?: number; methods?: number; signals?: number; verdict?: string;
  candidates?: number; groups?: number;
};
type Snapshot = { status: string; attempt: number; error_code?: string; events: Checkpoint[]; truncated: boolean };
type Checkpoints = Pick<Snapshot, "events" | "truncated">;
type Source = {
  session_id: string; native_session_id?: string; title?: string; archived: boolean; business_time?: string; ingested_at?: string;
};
type Sources = { items: Source[]; total: number };
type FormatTime = (value?: string) => string;
const pageSize = 25;
const ended = new Set(["succeeded", "failed", "cancelled"]);
const statusLabel: Record<string, string> = {
  queued: "排队中", running: "运行中", retry_wait: "等待重试", waiting_external: "等待外部结果",
  reconciling: "核对中", succeeded: "执行结束", failed: "失败", cancelled: "已取消",
};
const outcomes: Record<string, string> = {
  skip: "跳过", candidate_created: "已生成候选", merged_into_candidate: "已并入候选", already_staged: "候选已包含",
  no_new_experience: "没有新增经验", no_current_skill_sessions: "未发现使用当前 Skill 版本的会话",
  baseline_unavailable: "暂时无法读取基线", skill_unmounted: "Skill 未挂载", skill_unavailable: "Skill 不可用",
  draft_retained: "保留草稿", completed: "已完成", failed: "执行失败", historical_waiting: "等待远端返回",
  assessment_pending: "待验收", checklist_incomplete: "验收项未全部满足",
  partial: "部分完成",
  accept: "通过", reject: "未通过", inconclusive: "无法确定",
};

async function readCheckpoints(path: string, signal: AbortSignal, onSnapshot: (value: Snapshot) => void) {
  const response = await fetch(path, {
    credentials: "same-origin",
    headers: tenantHeaders(path, { Accept: "text/event-stream" }),
    signal,
  });
  if (!response.ok || !response.body || !response.headers.get("content-type")?.includes("text/event-stream")) {
    throw new Error("Task event stream unavailable");
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let rest = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) return;
      rest += value;
      let boundary: number;
      while ((boundary = rest.indexOf("\n\n")) !== -1) {
        const frame = rest.slice(0, boundary);
        rest = rest.slice(boundary + 2);
        if (frame.startsWith("data: ")) onSnapshot(JSON.parse(frame.slice(6)) as Snapshot);
      }
    }
  } finally {
    void reader.cancel().catch(() => {});
  }
}

function mergeEvents(earlier: Checkpoint[], later: Checkpoint[]) {
  return [...new Map([...earlier, ...later].map(event => [event.id, event])).values()].sort((a, b) =>
    Date.parse(a.at) - Date.parse(b.at) || a.at?.localeCompare(b.at) || a.id.localeCompare(b.id));
}

export function JobTimeline({ jobId, formatTime, finished, attempt }: {
  jobId: string; formatTime: FormatTime; finished?: string; attempt: number;
}) {
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [interrupted, setInterrupted] = useState(false);
  const [older, setOlder] = useState<"loading" | "error">();
  const [refresh, setRefresh] = useState(0);
  const timeline = useRef<HTMLOListElement>(null);
  const follow = useRef(true);
  const prior = useRef<AbortController | null>(null);
  const root = `/api/jobs/${encodeURIComponent(jobId)}/activity`;
  useLayoutEffect(() => {
    if (follow.current && timeline.current) timeline.current.scrollTop = timeline.current.scrollHeight;
  }, [snapshot]);
  useEffect(() => () => prior.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const receive = (value: Snapshot) => {
      if (controller.signal.aborted) return;
      setSnapshot(previous => previous ? {
        ...value, events: mergeEvents(previous.events, value.events), truncated: previous.truncated,
      } : value);
      setInterrupted(false);
    };
    async function connect() {
      let final = false;
      try {
        if (finished) {
          const value = await api<Checkpoints>(`${root}/checkpoints`, { signal: controller.signal });
          receive({ ...value, status: finished, attempt });
        } else {
          await readCheckpoints(`${root}/events`, AbortSignal.any([controller.signal, AbortSignal.timeout(55_000)]), value => {
            final = ended.has(value.status);
            receive(value);
          });
        }
      } catch {
        if (!controller.signal.aborted) setInterrupted(true);
      }
      if (!finished && !final && !controller.signal.aborted) timer = setTimeout(connect, 1_500);
    }
    void connect();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [root, finished, attempt, refresh]);

  async function loadOlder() {
    const event = snapshot?.events[0];
    if (!event || older === "loading") return;
    const controller = new AbortController();
    prior.current = controller;
    setOlder("loading");
    try {
      const query = new URLSearchParams({ before_at: event.at, before_id: event.id });
      const result = await api<Checkpoints>(`${root}/checkpoints?${query}`, { signal: controller.signal });
      if (controller.signal.aborted) return;
      follow.current = false;
      setSnapshot(previous => previous && {
        ...previous, events: mergeEvents(result.events, previous.events), truncated: result.truncated,
      });
      setOlder(undefined);
    } catch {
      if (!controller.signal.aborted) setOlder("error");
    }
  }

  return <div className="running-timeline" aria-label="执行过程">
    <div className="running-stream-heading"><strong>过程与输出</strong>
      <span><Radio size={13} aria-hidden="true" />{interrupted ? (finished ? "读取失败" : "正在重连") : !snapshot ? "正在连接"
        : ended.has(snapshot.status) ? "记录已完结" : "实时更新"}</span>
    </div>
    <p>{finished ? "这里保留当时保存的阶段结果。" : "已保存的过程会先显示；后台写入新结果后自动更新。"}</p>
    {snapshot && <p role="status">当前：{statusLabel[snapshot.status] || "状态待确认"}
      {snapshot.attempt > 0 && ` · 第 ${snapshot.attempt} 次执行`}</p>}
    {interrupted && <p role="status">暂未取得记录，已保留收到的结果。
      {finished && <button type="button" onClick={() => { setInterrupted(false); setRefresh(value => value + 1); }}>重试</button>}
    </p>}
    {snapshot?.truncated && <div className="running-timeline-more">
      <Button variant="outline" size="sm" disabled={older === "loading"} onClick={() => void loadOlder()}>
        {older === "loading" ? "正在读取…" : older === "error" ? "重试读取更早记录" : "查看更早的过程记录"}
      </Button>
    </div>}
    {snapshot && !snapshot.events.length && <p>暂未保存阶段记录。</p>}
    {!!snapshot?.events.length && <ol tabIndex={0} aria-label="已保存的执行记录" ref={timeline} onScroll={event => {
      const list = event.currentTarget;
      follow.current = list.scrollHeight - list.scrollTop - list.clientHeight < 24;
    }}>
      {snapshot.events.map(event => <li key={event.id}>
        <div className="running-event-title"><strong>{event.step}</strong><time dateTime={event.at}>{formatTime(event.at)}</time></div>
        {event.subject && <p className="running-event-subject">{event.subject}</p>}
        <div className="running-event-output">{[
          event.outcome && (outcomes[event.outcome] || event.outcome),
          !!event.session_count && `${event.session_count} 条会话`,
          event.notes != null && `${event.notes} 条经验草稿`,
          event.methods != null && `${event.methods} 条方法`,
          event.signals != null && `${event.signals} 条信号`,
          event.candidates != null && `${event.candidates} 个候选`,
          event.groups != null && `${event.groups} 个 Skill 分组`,
          event.verdict && `验收：${outcomes[event.verdict] || event.verdict}`,
        ].filter(Boolean).join(" · ")}</div>
        {event.summary && <p>{event.summary}</p>}
        {event.candidate && <p><a href={consoleLink("candidates", { candidate: event.candidate })}
          target="_blank" rel="noopener noreferrer">查看候选产出 <ArrowUpRight size={12} aria-hidden="true" /></a></p>}
        {event.files?.map(file => <p className="running-event-file" key={file}>{file}</p>)}
      </li>)}
    </ol>}
  </div>;
}

function consoleLink(view: string, focus: Record<string, string>) {
  const params = new URLSearchParams({ view, ...focus });
  const tenant = getActiveTenantId();
  if (tenant) params.set("tenant", tenant);
  return `?${params}`;
}

export function JobSources({ jobId, count, active, formatTime }: {
  jobId: string; count?: number; active: boolean; formatTime: FormatTime;
}) {
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{ offset: number; value?: Sources; error?: boolean }>();
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const value = await api<Sources>(
          `/api/jobs/${encodeURIComponent(jobId)}/activity/sources?limit=${pageSize}&offset=${offset}`,
          { signal: controller.signal },
        );
        if (!controller.signal.aborted) setData({ offset, value });
      } catch {
        if (!controller.signal.aborted) setData(previous => ({
          offset, value: previous?.offset === offset ? previous.value : undefined, error: true,
        }));
      }
      if (!controller.signal.aborted && active) timer = setTimeout(load, 12_000);
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [open, jobId, offset, active]);

  const page = data?.offset === offset ? data : undefined;
  const total = data?.value?.total ?? count;
  return <details className="running-facts running-sources" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary><strong>来源会话</strong>{total != null && <span>{total} 条</span>}
      <ChevronDown size={15} className="running-disclosure" aria-hidden="true" />
    </summary>
    {open && <div className="running-source-body">
      {page?.error && <p role="status">暂未取得来源会话{active ? "，系统会自动重试。" : "，关闭后可重新展开。"}</p>}
      {!page && <p role="status">正在读取来源会话…</p>}
      {!page?.error && page?.value?.total === 0 && <p>{active ? "当前还没有记录到来源会话。" : "这项任务没有记录来源会话。"}</p>}
      {!!page?.value?.items.length && <ul aria-label="本批来源会话">
        {page.value.items.map(item => {
          const ark = maSessionUrl(item.native_session_id || item.session_id);
          return <li key={item.session_id}>
            <strong>{item.title || item.native_session_id || item.session_id}</strong>
            {(item.business_time || item.ingested_at) && <p>
              {item.business_time && `发生 ${formatTime(item.business_time)}`}
              {item.business_time && item.ingested_at && " · "}
              {item.ingested_at && `入库 ${formatTime(item.ingested_at)}`}
            </p>}
            <div className="running-source-links">
              {ark && <a href={ark} target="_blank" rel="noopener noreferrer">方舟会话 <ArrowUpRight size={12} aria-hidden="true" /></a>}
              {item.archived && <a href={consoleLink("dashboard", { session_ref: item.session_id })} target="_blank" rel="noopener noreferrer">TE 归档 <ArrowUpRight size={12} aria-hidden="true" /></a>}
              {!ark && !item.archived && <span>暂无可打开的会话入口</span>}
            </div>
          </li>;
        })}
      </ul>}
      {(offset > 0 || (total ?? 0) > pageSize) && <div className="running-pages">
        <Button variant="outline" size="sm" disabled={!offset} onClick={() => setOffset(n => n - pageSize)}>上一页</Button>
        <span>第 {offset / pageSize + 1} 页</span>
        <Button variant="outline" size="sm" disabled={offset + pageSize >= (total ?? 0)}
          onClick={() => setOffset(n => n + pageSize)}>下一页</Button>
      </div>}
    </div>}
  </details>;
}
