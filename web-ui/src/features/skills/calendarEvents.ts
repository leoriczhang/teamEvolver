import { api } from "@/api/client";
import { type CandidateReplayRun, replayHistoryState } from "@/features/replay/CandidateReplayHistory";
import type { Candidate } from "@/features/skills/api/client";
import { jobState, taskTitle, type Job } from "./dashboard/RunningTasks";

export type EventKind = "candidate" | "replay" | "publication" | "experience" | "skill";
export type CalendarEvent = {
  kind: EventKind;
  id: string;
  timestamp: string;
  title: string;
  detail: string;
  status: string;
  processed?: boolean;
  job?: Job;
};

export const eventLabels: Record<EventKind, string> = {
  experience: "经验执行", skill: "Skill 执行", replay: "回放", candidate: "候选", publication: "发布",
};
const dateFormat = new Intl.DateTimeFormat("sv-SE", { dateStyle: "short", timeZone: "Asia/Shanghai" });
const timeFormat = new Intl.DateTimeFormat("zh-CN", {
  hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "Asia/Shanghai",
});
export const beijingDay = (date: Date) => dateFormat.format(date);
export const beijingTime = (timestamp: string) => timeFormat.format(new Date(timestamp));

export function addDays(day: string, count: number): string {
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + count);
  return date.toISOString().slice(0, 10);
}

export function monday(day: string): string {
  const weekday = new Date(`${day}T00:00:00Z`).getUTCDay();
  return addDays(day, -((weekday + 6) % 7));
}

const limit = 100;
type CalendarData = {
  events: CalendarEvent[]; unavailable: string[]; capped: string[]; available: number;
  historyMore: boolean; historyOffset: number;
};
type SourceResult = { events: CalendarEvent[]; capped: boolean; history?: { more: boolean; offset: number } };

function candidateEvents(item: Candidate): CalendarEvent[] {
  const title = item.skill_name || item.candidate_skill_name || item.job_id;
  const events: CalendarEvent[] = [{
    kind: "candidate", id: item.job_id, timestamp: item.created_at || "", title,
    detail: item.base_version ? `基线 v${item.base_version}` : "Skill 候选",
    processed: ["published", "rejected", "archived"].includes(item.review_status ?? ""),
    status: ({
      open: "待评审", validating: "验证中", published: "已发布", rejected: "已驳回", archived: "已归档",
    } as Record<string, string>)[item.review_status ?? ""] ?? "状态未记录",
  }];
  if (item.review_status === "published" && item.decided_at) {
    events.push({
      kind: "publication", id: item.job_id, timestamp: item.decided_at, title,
      detail: item.decision?.version != null ? `已发布版本 v${item.decision.version}` : "Skill 版本已发布",
      status: "已发布", processed: true,
    });
  }
  return events;
}

function replayEvent(run: CandidateReplayRun): CalendarEvent {
  const skills = run.members.map(member => member.skill_name);
  return {
    kind: "replay", id: run.run_id, timestamp: run.created_at,
    title: run.title || skills.join("、") || "候选回放",
    detail: skills.length ? skills.join("、") : "候选回放记录",
    status: replayHistoryState(run).label,
  };
}

export async function loadTaskHistory(week: string, offset: number, signal: AbortSignal) {
  const params = new URLSearchParams({ start: week, end: addDays(week, 6), limit: String(limit), offset: String(offset) });
  const data = await api<{ jobs: Job[]; has_more: boolean }>(`/api/jobs/history?${params}`, { signal });
  const events = data.jobs.map((job): CalendarEvent => ({
    kind: job.category === "experience" ? "experience" : "skill",
    id: job.job_id, timestamp: job.created_at || "", title: job.subject || taskTitle(job),
    status: jobState(job)[0], detail: job.subject ? `${taskTitle(job)} · 查看过程与输出` : "查看过程与输出",
    job,
  })).filter(event => Number.isFinite(Date.parse(event.timestamp)));
  return { events, historyMore: data.has_more, historyOffset: offset + data.jobs.length };
}

export async function loadCalendar(week: string, signal: AbortSignal): Promise<CalendarData> {
  const sources = [
    {
      label: "候选与发布",
      load: async (): Promise<SourceResult> => {
        const data = await api<{ candidates: Candidate[]; has_more: boolean }>(
          `/api/skill-candidates?scope=all&compact=true&limit=${limit}`, { signal },
        );
        return { events: data.candidates.flatMap(candidateEvents), capped: data.has_more };
      },
    },
    {
      label: "回放",
      load: async (): Promise<SourceResult> => {
        const data = await api<{ runs: CandidateReplayRun[]; has_more: boolean }>(
          `/api/replays/skill?limit=${limit}`, { signal },
        );
        return { events: data.runs.map(replayEvent), capped: data.has_more };
      },
    },
    {
      label: "任务执行历史",
      load: async (): Promise<SourceResult> => {
        const history = await loadTaskHistory(week, 0, signal);
        return { events: history.events, capped: false, history: { more: history.historyMore, offset: history.historyOffset } };
      },
    },
  ];
  const results = await Promise.allSettled(sources.map(source => source.load()));
  const data: CalendarData = { events: [], unavailable: [], capped: [], available: 0, historyMore: false, historyOffset: 0 };
  results.forEach((result, index) => {
    if (result.status === "rejected") {
      data.unavailable.push(sources[index].label);
      return;
    }
    data.available++;
    if (result.value.capped) data.capped.push(sources[index].label);
    if (result.value.history) {
      data.historyMore = result.value.history.more;
      data.historyOffset = result.value.history.offset;
    }
    data.events.push(...result.value.events.filter(event => Number.isFinite(Date.parse(event.timestamp))));
  });
  data.events.sort((a, b) => Date.parse(a.timestamp) - Date.parse(b.timestamp));
  return data;
}
