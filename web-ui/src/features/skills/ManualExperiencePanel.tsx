import { api } from "@/api/client";
import { EntityReferences } from "@/components/EntityReferences";
import { MarkdownDocument } from "@/components/MarkdownWorkspace";
import { Button } from "@/components/ui/button";
import { fmtTime } from "@/lib/format";
import { useEffect, useState } from "react";
import HistoricalExperienceSources from "./HistoricalExperienceSources";

const endpoint = "/api/skill-evolution/experience";
export type ExperienceTarget = { name: string; connection: string; source: string };
type Job = {
  command_id: string; target_skill: string; connection_id: string; created_at: string;
  outcome?: string; task_status?: string; error_code?: string;
};
type Result = {
  status: string; candidate_id?: string;
  notes: { path: string; markdown: string; sources: { session_id: string; turn: number }[] }[];
};
const outcomes: Record<string, string> = {
  candidate_created: "已加入 Skill 的待发布候选",
  merged_into_candidate: "已合入 Skill 的待发布候选",
  already_staged: "这些经验已收录",
  publication_in_progress: "候选正在发布；经验已保留",
  no_new_experience: "未提炼出可复用的新经验",
  no_topics_to_merge: "当前候选没有可归并的经验主题",
  no_open_candidate: "目标 Skill 没有待发布候选",
  already_covered: "已发布经验已覆盖这些做法",
  missing_optional_entry: "草稿已保留。目标 Skill 还没有按需查阅入口。",
  waiting_for_candidate_slot: "草稿已保留。目标 Skill 有待审候选，处理后可重试送审。",
  baseline_changed: "草稿已保留。提炼期间目标 Skill 版本变更，可重试送审。",
  baseline_unavailable: "草稿已保留。暂时无法核对目标 Skill 版本，可重试送审。",
  candidate_changed: "草稿已保留。归并期间候选有新改动，可重试归并。",
  consolidation_deferred: "草稿已保留。暂未完成归并，可重试。",
  invalid_experience: "草稿已保留。当前 Skill 包未通过经验文件检查。",
  skill_unavailable: "未找到目标 Skill，请核对 Skill 和连接。",
};
const taskLabels: Record<string, string> = {
  queued: "排队中", running: "正在提炼", retry_wait: "等待重试", failed: "任务失败",
  cancelled: "任务已取消", unavailable: "任务状态不可用", succeeded: "已完成",
};
const terminal = new Set(["failed", "cancelled", "unavailable", "succeeded"]);
const retryable = new Set([
  "missing_optional_entry", "waiting_for_candidate_slot", "baseline_changed", "baseline_unavailable", "invalid_experience",
  "candidate_changed", "consolidation_deferred",
]);
const targetKey = (target: ExperienceTarget) => JSON.stringify([target.connection, target.name]);

export default function ManualExperiencePanel({ targets, loading }: {
  targets: ExperienceTarget[]; loading: boolean;
}) {
  const [ids, setIds] = useState(() => new URLSearchParams(window.location.search).get("experience_session") || "");
  const [targetKeyValue, setTargetKey] = useState("");
  const [showArchives, setShowArchives] = useState(false);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [selected, setSelected] = useState("");
  const [result, setResult] = useState<{ id: string; data: Result } | null>(null);
  const [formError, setFormError] = useState("");
  const [readError, setReadError] = useState("");
  const [detailError, setDetailError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [reload, setReload] = useState(0);
  const target = targets.find(item => targetKey(item) === targetKeyValue);
  const activeJob = jobs.find(job => job.command_id === selected);
  const activeResult = result?.id === selected ? result.data : null;
  const sourceIds = [...new Set(ids.trim().split(/[\s,，]+/).filter(Boolean))];

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      let delay = 5000;
      try {
        const data = await api<{ jobs: Job[] }>(endpoint, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setJobs(data.jobs);
        setReadError("");
        if (data.jobs.some(job => !job.outcome && !terminal.has(job.task_status || ""))) delay = 2000;
      } catch (error) {
        if (!controller.signal.aborted) setReadError((error as Error).message);
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(refresh, delay);
      }
    }
    void refresh();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [reload]);

  const outcome = activeJob?.outcome;
  useEffect(() => {
    if (!selected || !outcome) return;
    const controller = new AbortController();
    const path = `/api/skill-evolution/jobs/${encodeURIComponent(selected)}/result`;
    api<{ result: Result }>(path, { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted) setResult({ id: selected, data: data.result });
    }).catch(error => {
      if (!controller.signal.aborted) setDetailError(error.message);
    });
    return () => controller.abort();
  }, [selected, outcome, reload]);

  async function submit(body: Record<string, unknown>) {
    setSubmitting(true);
    setFormError("");
    try {
      const job = await api<{ job_id: string }>(endpoint, { method: "POST", body: JSON.stringify(body) });
      setSelected(job.job_id);
      setDetailError("");
      setReload(value => value + 1);
    } catch (error) {
      setFormError((error as Error).message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="grid gap-5 border-b border-border bg-muted/25 p-5 lg:grid-cols-2">
      <form className="min-w-0 space-y-3" onSubmit={event => {
        event.preventDefault();
        if (target && sourceIds.length >= 1 && sourceIds.length <= 10 && !submitting) {
          void submit({ session_ids: sourceIds, target_skill: target.name, connection_id: target.connection });
        }
      }}>
        <h3 className="text-base font-semibold">从历史会话提炼</h3>
        <p className="text-sm text-muted-foreground">
          自动提炼只使用实际用到最新版 Skill 的会话。这里可以手动选取旧版本会话，提炼结果进入目标 Skill 的待发布候选。
        </p>
        <label className="block space-y-1 text-sm font-medium">
          <span>目标 Skill</span>
          <select value={targetKeyValue} onChange={event => {
            const next = targets.find(item => targetKey(item) === event.target.value);
            if (target && next && target.connection !== next.connection) setIds("");
            setTargetKey(event.target.value);
          }} className="block w-full rounded-md border border-input bg-background p-2 text-sm">
            <option value="">{loading ? "正在读取 Skill…" : "选择已发布的 Skill"}</option>
            {targets.map(item => <option key={targetKey(item)} value={targetKey(item)}>
              {item.name} · {item.source}
            </option>)}
          </select>
        </label>
        <Button type="button" variant="outline" size="sm" disabled={!target} aria-expanded={showArchives && !!target}
          onClick={() => setShowArchives(value => !value)}>
          {showArchives ? "收起历史归档" : "浏览历史归档"}
        </Button>
        {target && showArchives && <HistoricalExperienceSources key={target.connection}
          connection={target.connection} selected={sourceIds} onToggle={id =>
            setIds((sourceIds.includes(id) ? sourceIds.filter(value => value !== id) : [...sourceIds, id]).join("\n"))
          } />}
        <label className="block space-y-1 text-sm font-medium">
          <span>会话归档 ID（最多 10 条）</span>
          <textarea rows={3} value={ids} onChange={event => setIds(event.target.value)}
            placeholder="一行一个 ID，也可用逗号分隔"
            className="block w-full resize-y rounded-md border border-input bg-background p-2 font-mono text-sm" />
        </label>
        <Button type="submit" size="sm" disabled={submitting || !target || !sourceIds.length || sourceIds.length > 10}>
          {submitting ? "正在提交…" : "开始提炼"}
        </Button>
        <Button type="button" variant="outline" size="sm" className="ml-2" disabled={submitting || !target}
          onClick={() => target && void submit({
            target_skill: target.name, connection_id: target.connection, merge_topics: true,
          })}>
          归并候选已有经验
        </Button>
        {formError && <p role="alert" className="text-sm text-destructive">{formError}</p>}
      </form>
      <div className="min-w-0 space-y-3 rounded-md border border-border bg-background p-4">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold">最近提炼任务</h3>
          <Button variant="ghost" size="sm" onClick={() => { setDetailError(""); setReload(i => i + 1); }}>刷新任务</Button>
        </div>
        {readError && <p role="alert" className="text-sm text-destructive">读取任务失败：{readError}</p>}
        {!!jobs.length && (
          <select aria-label="提炼任务" value={activeJob ? selected : ""} onChange={event => {
            setSelected(event.target.value); setDetailError("");
          }} className="block w-full rounded-md border border-input bg-background p-2 text-sm">
            <option value="">选择一条任务查看结果</option>
            {jobs.map(job => <option key={job.command_id} value={job.command_id}>
              {job.target_skill} · {fmtTime(job.created_at)} · {job.outcome
                ? outcomes[job.outcome] || job.outcome : taskLabels[job.task_status || ""] || job.task_status}
            </option>)}
          </select>
        )}
        <p role="status" className="text-sm text-muted-foreground">
          {activeJob?.outcome ? outcomes[activeJob.outcome] || activeJob.outcome
            : activeJob ? [taskLabels[activeJob.task_status || ""] || activeJob.task_status, activeJob.error_code].filter(Boolean).join(" · ")
              : selected ? "任务已提交，正在读取状态…" : jobs.length ? "" : "暂无提炼任务。"}
        </p>
        {detailError && <p role="alert" className="text-sm text-destructive">{detailError}</p>}
        {activeResult?.candidate_id && <EntityReferences text={`<candidate>${activeResult.candidate_id}</candidate>`}
          connectionId={activeJob?.connection_id} />}
        {activeResult?.notes.map(note => (
          <details key={note.path} className="rounded-md border border-border px-3 py-2 text-sm">
            <summary className="cursor-pointer font-medium">{note.markdown.split("\n")[0].replace(/^# /, "")}</summary>
            <MarkdownDocument content={note.markdown} />
            <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
              {note.sources.map(source => <span key={`${source.session_id}:${source.turn}`}>
                <EntityReferences text={`<session>${source.session_id}</session>`} /> · 归档第 {source.turn} 轮
              </span>)}
            </div>
          </details>
        ))}
        {!!activeResult?.notes.length && retryable.has(activeResult.status) &&
          <Button type="button" size="sm" variant="outline" disabled={submitting}
            onClick={() => void submit({ draft_job_id: selected })}>重试送审</Button>}
      </div>
    </div>
  );
}
