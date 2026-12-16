import { Activity, ArrowLeft, ArrowRight, Beaker, ChevronDown, ChevronRight, Layers, RefreshCw, Sparkles, X } from "lucide-react";
import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { Dialog } from "radix-ui";

import { api } from "@/api/client";
import { Pill, type PillTone } from "@/components/common";
import { Button } from "@/components/ui/button";
import { JobSources, JobTimeline } from "./JobProcess";
import "./runningTasks.css";

const PREVIEW = 4;
const PAGE = 12;
const categories = { experience: "经验", skill: "Skill", replay: "回放" };
type Category = keyof typeof categories;
export type Job = {
  job_id: string;
  category: Category;
  kind: string;
  status: string;
  attempt: number;
  error_code?: string;
  cancel_requested?: boolean;
  subject_id?: string;
  subject?: string;
  created_at?: string;
  updated_at?: string;
  next_check_at?: string;
  total?: number;
  completed?: number;
  source_count?: number;
  checkpoints?: number;
  outcome?: string;
};
type JobPage = { jobs: Job[]; has_more: boolean };
const titles: Record<string, string> = {
  "skill.experience": "经验提炼与归并",
  "skill.evolve": "Skill 进化",
  "skill.validate": "候选验证",
  "ma.skill": "Skill 云端变更",
  "replay.run": "Skill 回放",
  "dataset.run": "数据集回放",
};
const states: Record<string, [string, PillTone, string]> = {
  queued: ["排队中", "gray", "等待分配执行资源"],
  running: ["运行中", "blue", "正在执行"],
  waiting_external: ["等待外部结果", "amber", "已提交外部执行，等待结果返回"],
  retry_wait: ["等待重试", "amber", "已暂停本次执行，等待下一次尝试"],
  reconciling: ["核对中", "amber", "正在核对执行结果"],
  succeeded: ["执行结束", "green", "任务已结束，请查看处理结果"],
  failed: ["失败", "red", "任务执行失败"],
  cancelled: ["已取消", "gray", "任务已取消"],
};
const outcomes: Record<string, string> = {
  already_staged: "已并入候选",
  no_new_experience: "没有新增经验",
  baseline_changed: "基线已变化",
  baseline_unavailable: "暂时无法读取基线",
  skill_unavailable: "Skill 不可用",
  skill_unmounted: "Skill 未挂载",
  stale: "候选已变更，当前任务已结束",
  blocked: "验证受阻",
  evaluated: "已完成评估",
};
const errors: Record<string, string> = {
  ma_replay_waiting: "等待 MA 回放返回",
  replay_capacity_unavailable: "等待回放容量",
  topic_merge_deferred: "经验主题归并已推迟",
  experience_incomplete: "部分经验分组尚未完成，等待重试",
};
const runningStages: Record<string, string> = {
  "skill.experience": "正在处理本批经验",
  "skill.evolve": "正在执行本轮 Skill 进化",
  "skill.validate": "正在验证候选 Skill",
  "ma.skill": "正在执行云端变更",
  "replay.run": "正在处理回放用例",
  "dataset.run": "正在处理回放用例",
};
const terminal = new Set(["succeeded", "failed", "cancelled"]);
const stamp = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  second: "2-digit", hour12: false,
});
const jobTime = (value?: string) => value && Number.isFinite(Date.parse(value)) ? stamp.format(new Date(value)) : "未记录";
export const jobState = (job: Job) => states[job.status] || ["状态待确认", "gray", "等待状态同步"] as const;
export const taskTitle = (job: Job) => titles[job.kind] || categories[job.category];
const jobIcon = { experience: Sparkles, skill: Layers, replay: Beaker };

function useJobPoll<T>(path: string, refresh: number, delay: number, until?: (value: T) => boolean) {
  const [data, setData] = useState<{ path: string; value?: T; error?: boolean }>();
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const value = await api<T>(path, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setData({ path, value });
        if (until?.(value)) return;
      } catch {
        if (controller.signal.aborted) return;
        setData(previous => ({ path, value: previous?.path === path ? previous.value : undefined, error: true }));
      }
      timer = setTimeout(load, delay);
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [path, refresh, delay, until]);
  return data?.path === path ? data : undefined;
}

const jobFinished = (value: Job) => terminal.has(value.status);

export default function RunningTasks({ refresh }: { refresh: number }) {
  const preview = useJobPoll<JobPage>(`/api/jobs/active?limit=${PREVIEW}`, refresh, 15_000);
  const [panel, setPanel] = useState<"list" | "detail" | null>(null);
  const [selected, setSelected] = useState<Job | null>(null);
  const [category, setCategory] = useState<Category | "">("");
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const opener = useRef<HTMLButtonElement | null>(null);
  const returnToList = useRef(false);
  const list = useJobPoll<JobPage>(panel === "list"
    ? `/api/jobs/active?limit=${PAGE}&offset=${offset}${category ? `&category=${category}` : ""}` : "", revision, 15_000);
  const detail = useJobPoll<Job>(panel === "detail" && selected
    ? `/api/jobs/${encodeURIComponent(selected.job_id)}/activity` : "", revision, 4_000, jobFinished);
  const current = detail?.value || selected;

  function openDetail(event: MouseEvent<HTMLButtonElement>, job: Job, fromList = false) {
    if (!fromList) opener.current = event.currentTarget;
    returnToList.current = fromList;
    setSelected(job);
    setPanel("detail");
  }

  return <>
    <section className="console-lane running-lane" aria-label="运行中">
      <header><span className="workspace-icon workspace-lavender"><Activity size={17} aria-hidden="true" /></span>
        <h2>运行中</h2>
      </header>
      {preview?.error && <p role="status" className="console-lane-notice">任务暂未同步，系统会自动重试。</p>}
      {!!preview?.value?.jobs.length && <ul className="running-list">
        {preview.value.jobs.map(job => <li key={job.job_id}><JobRow job={job} onClick={event => openDetail(event, job)} /></li>)}
      </ul>}
      {!preview?.error && !preview?.value?.jobs.length && <p className="console-lane-notice">
        {preview?.value ? "暂无活跃的经验、Skill 或回放任务。" : "正在读取活跃任务…"}
      </p>}
      <footer>
        {preview?.value?.has_more && <span>还有更多任务</span>}
        <button type="button" onClick={event => {
          opener.current = event.currentTarget;
          setCategory(""); setOffset(0); setPanel("list");
        }}>查看全部任务<ArrowRight size={13} aria-hidden="true" /></button>
      </footer>
    </section>
    <TaskDrawer open={panel !== null} onClose={() => setPanel(null)}
        restoreFocus={() => {
          if (opener.current?.isConnected) opener.current.focus();
          else document.querySelector<HTMLButtonElement>(".running-lane footer button")?.focus();
        }}
        title={panel === "detail" && current ? taskTitle(current) : "运行任务"}
        description={panel === "detail" && current
          ? current.subject || current.subject_id || categories[current.category]
          : "查看当前租户正在执行、排队或等待的任务。"}
        eyebrow={panel === "detail" ? "运行详情" : "工作台"} onRefresh={() => setRevision(n => n + 1)}
        back={panel === "detail" && returnToList.current ? () => setPanel("list") : undefined}>
            {panel === "detail" && current && <>
              {detail?.error && <p className="running-notice" role="status">
                暂未取得最新详情，当前显示上次获取的状态，系统会自动重试。
              </p>}
              <JobDetail key={current.job_id} job={current} pending={!detail?.value && !detail?.error} />
            </>}
            {panel === "list" && <>
              <div className="running-filters" aria-label="筛选任务类型" role="group">
                {(["", "experience", "skill", "replay"] as const).map(type => <button
                  key={type} type="button" aria-pressed={category === type}
                  onClick={() => { setCategory(type); setOffset(0); }}>{type ? categories[type] : "全部"}</button>)}
              </div>
              {list?.error && <p className="running-notice" role="status">任务暂未同步，系统会自动重试。</p>}
              {!!list?.value?.jobs.length && <ul className="running-full-list">
                {list.value.jobs.map(job => <li key={job.job_id}><JobRow job={job} onClick={event => openDetail(event, job, true)} /></li>)}
              </ul>}
              {!list?.error && !list?.value?.jobs.length && <p className="running-notice" role="status">
                {list?.value ? (offset ? "本页目前没有活跃任务。" : "此分类暂无活跃任务。") : "正在读取任务…"}
              </p>}
              {(offset > 0 || list?.value?.has_more) && <div className="running-pages">
                <Button variant="outline" size="sm" disabled={!offset} onClick={() => setOffset(n => n - PAGE)}>上一页</Button>
                <span>第 {offset / PAGE + 1} 页</span>
                <Button variant="outline" size="sm" disabled={!list?.value?.has_more} onClick={() => setOffset(n => n + PAGE)}>下一页</Button>
              </div>}
            </>}
    </TaskDrawer>
  </>;
}

function TaskDrawer({ open, title, description, eyebrow, onClose, onRefresh, restoreFocus, back, children }: {
  open: boolean; title: string; description: string; eyebrow: string; onClose: () => void; onRefresh: () => void;
  restoreFocus: () => void; back?: () => void; children: ReactNode;
}) {
  return <Dialog.Root open={open} onOpenChange={value => { if (!value) onClose(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="running-overlay" />
      <Dialog.Content className="running-drawer" onCloseAutoFocus={event => {
        event.preventDefault();
        restoreFocus();
      }}>
        <header className="running-drawer-head">
          <div className="running-drawer-tools">
            {back && <Button type="button" variant="ghost" size="sm" onClick={back}><ArrowLeft aria-hidden="true" />全部任务</Button>}
            <div className="running-drawer-actions">
              <Button variant="ghost" size="icon-sm" aria-label="刷新任务" title="刷新任务" onClick={onRefresh}>
                <RefreshCw size={16} aria-hidden="true" />
              </Button>
              <Dialog.Close asChild><Button variant="ghost" size="icon-sm" aria-label="关闭运行详情">
                <X size={18} aria-hidden="true" />
              </Button></Dialog.Close>
            </div>
          </div>
          <div className="running-eyebrow"><Activity size={14} aria-hidden="true" />{eyebrow}</div>
          <Dialog.Title>{title}</Dialog.Title>
          <Dialog.Description>{description}</Dialog.Description>
        </header>
        <div className="running-drawer-body">{children}</div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

export function HistoricalTaskDrawer({ job, onClose, restoreFocus }: {
  job: Job | null; onClose: () => void; restoreFocus: () => void;
}) {
  const [refresh, setRefresh] = useState(0);
  const detail = useJobPoll<Job>(job ? `/api/jobs/${encodeURIComponent(job.job_id)}/activity` : "", refresh, 4_000, jobFinished);
  const current = detail?.value || job;
  return <TaskDrawer open={!!job} title={current ? taskTitle(current) : "运行历史"}
    description={current?.subject || (current ? categories[current.category] : "历史任务的执行记录")}
    eyebrow="运行历史" onClose={onClose} restoreFocus={restoreFocus} onRefresh={() => setRefresh(n => n + 1)}>
    {detail?.error && <p className="running-notice" role="status">暂未取得最新状态，已保留日历上的任务记录。</p>}
    {current && <JobDetail key={current.job_id} job={current} pending={!detail?.value && !detail?.error} openProcess />}
  </TaskDrawer>;
}

function JobRow({ job, onClick }: { job: Job; onClick: (event: MouseEvent<HTMLButtonElement>) => void }) {
  const [label, tone] = jobState(job);
  const Icon = jobIcon[job.category];
  return <button type="button" className="running-row" onClick={onClick}>
    <span className={`running-type running-type-${job.category}`}><Icon size={15} aria-hidden="true" /></span>
    <span className="console-lane-copy">
      <strong>{taskTitle(job)}</strong>
      <small>{job.subject_id ? `${job.subject_id} · ` : ""}提交于 {jobTime(job.created_at)}</small>
    </span>
    <Pill tone={tone}>{label}</Pill>
    <ChevronRight size={13} aria-hidden="true" />
  </button>;
}

function JobDetail({ job, pending, openProcess = false }: { job: Job; pending: boolean; openProcess?: boolean }) {
  const [showProcess, setShowProcess] = useState(openProcess);
  const [label, tone, stage] = jobState(job);
  const done = terminal.has(job.status);
  const quantitative = typeof job.total === "number" && job.total > 0 && typeof job.completed === "number";
  const completed = quantitative ? Math.min(job.completed!, job.total!) : 0;
  const full = quantitative && completed === job.total;
  const animated = !quantitative && ["running", "reconciling"].includes(job.status);
  const waitingForMA = job.error_code === "ma_replay_waiting" && !done;
  const waitingForCapacity = job.error_code === "replay_capacity_unavailable" && !done;
  const stageLabel = waitingForCapacity ? errors.replay_capacity_unavailable : waitingForMA ? errors.ma_replay_waiting
    : job.status === "running" ? runningStages[job.kind] || stage : stage;
  return <>
    <details className="running-progress" aria-label="任务进度" open={showProcess} onToggle={event => setShowProcess(event.currentTarget.open)}>
      <summary className="running-progress-summary">
      <span className="running-progress-heading"><strong>执行进度</strong><span><Pill tone={tone}>{label}</Pill>
        <ChevronDown size={15} className="running-disclosure" aria-hidden="true" /></span></span>
      <span className="running-stage"><strong>{stageLabel}</strong>
        {quantitative && <span>{completed} / {job.total} 个用例已处理</span>}
      </span>
      {quantitative ? <progress max={job.total} value={completed} aria-label="已处理回放用例" />
        : animated ? <progress aria-label="任务执行中，暂无法量化" />
        : <span className={`running-progress-track${job.status === "succeeded" ? " running-progress-ended" : ""}`} aria-hidden="true" />}
      <span className="running-progress-caption">{pending ? "正在读取当前任务的运行详情…"
        : quantitative ? (full ? "用例已处理完，执行状态与验证结论分别记录。" : "按已保存的用例结果更新，未返回的用例不计入。")
        : done ? "状态来自任务的最终回执。" : "当前没有可量化的完成比例，按实际执行状态更新。"}</span>
      </summary>
      {showProcess && <JobTimeline jobId={job.job_id} formatTime={jobTime} attempt={job.attempt}
        finished={done ? job.status : undefined} />}
    </details>
    <section className="running-facts" aria-label="运行信息">
      <h3>运行信息 <small>北京时间</small></h3>
      <dl>
        <div><dt>提交时间</dt><dd>{jobTime(job.created_at)}</dd></div>
        <div><dt>状态记录更新</dt><dd>{jobTime(job.updated_at)}</dd></div>
        <div><dt>执行尝试</dt><dd>{job.attempt ? `第 ${job.attempt} 次` : "尚未开始"}</dd></div>
        {job.next_check_at && <div><dt>{job.status === "retry_wait" ? "可重试时间" : "下次可检查时间"}</dt><dd>{jobTime(job.next_check_at)}</dd></div>}
        {!!job.checkpoints && <div><dt>已记录处理检查点</dt><dd>{job.checkpoints} 个</dd></div>}
        {job.outcome && <div><dt>处理结果</dt><dd>{outcomes[job.outcome] || job.outcome}</dd></div>}
        {job.cancel_requested && !done && <div><dt>停止请求</dt><dd>等待执行器确认</dd></div>}
        {job.error_code && !waitingForMA && !waitingForCapacity && <div><dt>运行提示</dt><dd>{errors[job.error_code] || job.error_code}</dd></div>}
        <div className="running-id"><dt>任务编号</dt><dd>{job.job_id}</dd></div>
      </dl>
    </section>
    {(job.category === "experience" || (job.category === "skill" && job.kind !== "ma.skill")) &&
      <JobSources jobId={job.job_id} count={job.source_count} active={!done} formatTime={jobTime} />}
  </>;
}
