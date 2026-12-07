import {
  ArrowUpRight, CalendarDays, ChevronLeft, ChevronRight, CircleCheck, FileDiff, FlaskConical,
  RefreshCw, SlidersHorizontal, Workflow,
} from "lucide-react";
import { useEffect, useState } from "react";

import { PageHeader } from "@/components/common";
import { Button } from "@/components/ui/button";
import { addDays, beijingDay, beijingTime, eventLabels, loadCalendar, monday } from "./calendarEvents";
import type { CalendarEvent, EventKind } from "./calendarEvents";
import "./evolutionCalendar.css";

const icons = { replay: FlaskConical, candidate: FileDiff, cycle: Workflow, publication: CircleCheck };
const kinds = Object.keys(eventLabels) as EventKind[];
const weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const monthDay = (date: string) => date.slice(5).replace("-", ".");
const weekLabel = (start: string) => `${monthDay(start)} – ${monthDay(addDays(start, 6))}`;

function EventCard({ event, onOpen }: { event: CalendarEvent; onOpen: (event: CalendarEvent) => void }) {
  const Icon = icons[event.kind];
  return (
    <button type="button" className={`calendar-event calendar-${event.kind}`} onClick={() => onOpen(event)}>
      <span className="calendar-event-head">
        <span className="calendar-event-icon"><Icon aria-hidden="true" size={16} /></span>
        <span className="min-w-0">
          <strong>{event.title}</strong>
          <time dateTime={event.timestamp}>{beijingTime(event.timestamp)} · {eventLabels[event.kind]}</time>
        </span>
      </span>
      <span className="calendar-event-detail">{event.detail}</span>
      <span className="calendar-event-foot">
        <span>{event.status}</span>
        <ArrowUpRight aria-hidden="true" size={14} />
      </span>
    </button>
  );
}

export default function EvolutionCalendarView({ onOpen }: { onOpen: (event: CalendarEvent) => void }) {
  const [today] = useState(() => beijingDay(new Date()));
  const current = monday(today);
  const [week, setWeek] = useState(current);
  const [kind, setKind] = useState<EventKind | "">("");
  const [data, setData] = useState<Awaited<ReturnType<typeof loadCalendar>> | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    void loadCalendar(controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setData(result);
      setLoading(false);
    });
    return () => controller.abort();
  }, [refresh]);

  const end = addDays(week, 6);
  const days = Array.from({ length: 7 }, (_, i) => addDays(week, i));
  const recentWeek = week === current ? current : addDays(week, 7);
  const weeks = [-14, -7, 0].map(n => addDays(recentWeek, n));
  const rows = new Map<string, CalendarEvent[]>();
  let count = 0;
  for (const event of data?.events ?? []) {
    if (kind && event.kind !== kind) continue;
    const day = beijingDay(new Date(event.timestamp));
    if (day < week || day > end) continue;
    const items = rows.get(day) ?? [];
    items.push(event);
    rows.set(day, items);
    count++;
  }
  const complete = !data?.unavailable.length && !data?.capped.length;

  return (
    <>
      <PageHeader
        title="进化日历"
        description="按实际发生日期查看团队回放、候选、发布和进化周期。"
        actions={<Button size="sm" className="rounded-full" onClick={() => setWeek(current)}>
          <CalendarDays aria-hidden="true" className="size-4" />回到本周
        </Button>}
      />
      <div className="calendar-view">
        <section className="calendar-surface" aria-label="团队日程" aria-busy={loading}>
          <div className="calendar-toolbar">
            <h2>团队日程</h2>
            <div className="calendar-controls">
              {!!data?.available && <span>{count} 条可见记录</span>}
              <label className="calendar-filter">
                <SlidersHorizontal aria-hidden="true" size={14} />
                <select aria-label="筛选日程类型" value={kind} onChange={e => setKind(e.target.value as EventKind | "")}>
                  <option value="">全部类型</option>
                  {kinds.map(value => <option key={value} value={value}>{eventLabels[value]}</option>)}
                </select>
              </label>
              <Button variant="ghost" size="icon-sm" aria-label="刷新日历" disabled={loading}
                onClick={() => setRefresh(value => value + 1)}>
                <RefreshCw aria-hidden="true" className="size-4" />
              </Button>
            </div>
          </div>
          <div className="calendar-weekbar">
            <div className="calendar-week-picker" role="group" aria-label="选择周">
              <button type="button" aria-label="上一周" onClick={() => setWeek(value => addDays(value, -7))}>
                <ChevronLeft aria-hidden="true" size={15} />
              </button>
              {weeks.map(start => <button key={start} type="button" aria-pressed={start === week}
                onClick={() => setWeek(start)}>{weekLabel(start)}</button>)}
              <button type="button" aria-label="下一周" disabled={week >= current}
                onClick={() => setWeek(value => addDays(value, 7))}>
                <ChevronRight aria-hidden="true" size={15} />
              </button>
            </div>
            <span className="calendar-week-label">{week.slice(0, 4)} · {weekLabel(week)} · UTC+8</span>
          </div>
          {data?.unavailable.length ? <p role="alert" className="calendar-notice">
            暂时无法读取：{data.unavailable.join("、")}。可点击刷新重试。
          </p> : null}
          {data?.capped.length ? <p className="calendar-notice">
            {data.capped.join("、")}仅加载最近 100 条记录，较早日期可能显示不完整。
          </p> : null}
          {data?.available ? <div className="calendar-days">
            {days.map((day, i) => {
              const items = rows.get(day) ?? [];
              return <section key={day} className="calendar-day" aria-label={`${day} ${weekdays[i]}`}>
                <header className="calendar-day-label">
                  <time dateTime={day}>{day.slice(-2)}</time>
                  <span>{weekdays[i]}</span>
                  {day === today && <span className="calendar-today">今天</span>}
                </header>
                {items.length ? <div className="calendar-event-grid">
                  {items.map(event => <EventCard key={`${event.kind}:${event.id}`} event={event} onOpen={onOpen} />)}
                </div> : <p className="calendar-empty">
                  {complete ? (kind ? "没有此类型的记录" : "暂无记录") : "已加载的数据中没有记录"}
                </p>}
              </section>;
            })}
          </div> : loading ? <p role="status" className="calendar-loading">正在读取团队日程…</p> : null}
          <footer className="calendar-footer">
            <ul aria-label="日程图例">
              {kinds.map(value => <li key={value} className={`calendar-${value}`}><i aria-hidden="true" />{eventLabels[value]}</li>)}
            </ul>
            <span>北京时间 · 只显示已记录的活动</span>
          </footer>
        </section>
      </div>
    </>
  );
}
