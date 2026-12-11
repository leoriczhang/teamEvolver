import { api } from "@/api/client";
import { Pill } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { fmtTime } from "@/lib/format";
import { ChevronDown, Search } from "lucide-react";
import { useEffect, useState } from "react";

const levels = {
  info: { label: "信息", tone: "gray" },
  warning: { label: "警告", tone: "amber" },
  error: { label: "错误", tone: "red" },
} as const;
const events: Record<string, string> = {
  "worker.task_started": "Worker 开始执行",
  "worker.task_transition": "Worker 更新任务状态",
  "worker.task_handler_error": "Worker 执行异常",
  "worker.task_result_write_failed": "任务状态写入失败",
  "worker.task_lease_lost": "Worker 失去任务所有权",
  "skill.evolution_partial": "部分进化分组未完成",
  "skill.group_failed": "进化分组未完成",
  "model.output_invalid": "模型输出未通过校验",
  "model.request_failed": "模型请求失败",
};
const values: Record<string, string> = {
  empty_response: "模型返回为空",
  output_truncated: "模型输出达到长度上限",
  invalid_json: "JSON 无法解析",
  missing_array: "缺少预期数组字段",
  invalid_array_type: "预期字段不是数组",
  invalid_array_item: "数组包含非对象元素",
  succeeded: "执行完成",
  failed: "失败",
  partial: "部分完成",
  retry_wait: "等待重试",
  waiting_external: "等待外部结果",
  reconciling: "正在对账",
  cancelled: "已取消",
  __no_skill__: "未关联 Skill 的会话组",
  evidence_extraction: "证据提取",
  candidate_planning: "候选规划",
  CandidateChangedDuringPlanning: "规划期间候选已更新，只重试这一组",
  dataset_requires_self_contained_text_session: "来源会话未通过数据集合成准入",
  dataset_material_arrived_after_task: "素材在任务开始后才出现，当前回放不能按原顺序挂载",
  dataset_original_attachments_unavailable: "原始附件无法取得或校验，请检查来源文件",
  dataset_requires_three_real_delivery_rounds: "来源会话未达到三轮真实交付",
  dataset_original_checklist_invalid: "原会话验收清单无法核对",
  dataset_final_delivery_synthesis_unavailable: "最终交付清单暂未合成",
  dataset_delivery_evidence_unavailable: "暂无法核对交付轮次",
  dataset_synthesis_source_unavailable: "找不到与候选绑定的原始会话",
};
function displayValue(value: string | number | undefined) {
  return typeof value === "string" && Object.prototype.hasOwnProperty.call(values, value) ? values[value] : value;
}
const fields: Record<string, string> = {
  stage: "阶段", reason: "原因", validation_error: "校验结论", expected_key: "预期字段",
  batch_id: "批次 ID", batch_size: "批次轮次数", format_attempt: "格式校验次数",
  model: "模型", finish_reason: "停止原因", response_id: "模型响应 ID", request_id: "模型请求 ID",
  input_tokens: "输入 Token", output_tokens: "输出 Token", max_output_tokens: "输出 Token 上限",
  output_chars: "输出字符数", parse_position: "JSON 失败位置", http_status: "HTTP 状态码",
  status: "状态", error_code: "错误码", error_type: "异常类型", retry_task_id: "重试任务 ID",
  group_count: "分组数", failed_group_count: "失败分组数", skill_group: "Skill 分组", session_count: "涉及会话",
};
type LogLevel = keyof typeof levels;
type Filters = { taskId: string; level: LogLevel | ""; days: number };
type Entry = {
  id: string; occurred_at: string; task_id: string; task_kind: string; attempt: number;
  level: LogLevel; event: string; details: Record<string, string | number>;
};
type Page = { items: Entry[]; next_cursor: string | null };

export default function TaskLogsView({ initialTaskId = "" }: { initialTaskId?: string }) {
  const [filters, setFilters] = useState<Filters>({ taskId: initialTaskId, level: "", days: initialTaskId ? 14 : 1 });
  const [query, setQuery] = useState(filters);
  const [cursors, setCursors] = useState<string[]>([]);
  const [page, setPage] = useState<Page>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);

  function search(next: Filters) {
    setFilters(next);
    setQuery({ ...next, taskId: next.taskId.trim() });
    setCursors([]);
  }

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ days: String(query.days) });
    if (query.taskId) params.set("task_id", query.taskId);
    if (query.level) params.set("level", query.level);
    const cursor = cursors[cursors.length - 1];
    if (cursor) params.set("before_id", cursor);
    setBusy(true);
    setError("");
    api<Page>(`/api/operations/task-logs?${params}`, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setPage(data); })
      .catch((err: Error) => { if (!controller.signal.aborted) setError(err.message); })
      .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [query, cursors]);

  const focusTask = (taskId: string) => search({ taskId, level: "", days: 14 });
  const selectClass = "mt-1 h-9 w-full rounded-lg border border-border bg-background px-2 text-sm";

  return <div className="mx-auto max-w-[1260px] space-y-4 p-5">
    <div className="rounded-xl border border-border bg-card p-4">
      <form className="grid items-end gap-3 sm:grid-cols-[minmax(0,1fr)_130px_140px_auto]"
        onSubmit={e => { e.preventDefault(); search(filters); }}>
        <label className="min-w-0 text-xs font-semibold">任务 ID
          <Input className="mt-1 font-mono" value={filters.taskId} placeholder="粘贴完整任务 ID" maxLength={512}
            onChange={e => setFilters({ ...filters, taskId: e.target.value })} />
        </label>
        <label className="text-xs font-semibold">级别
          <select className={selectClass} value={filters.level}
            onChange={e => setFilters({ ...filters, level: e.target.value as Filters["level"] })}>
            <option value="">全部级别</option>
            {Object.entries(levels).map(([key, { label }]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        <label className="text-xs font-semibold">时间范围
          <select className={selectClass} value={filters.days}
            onChange={e => setFilters({ ...filters, days: Number(e.target.value) })}>
            <option value={1}>最近 24 小时</option><option value={7}>最近 7 天</option><option value={14}>最近 14 天</option>
          </select>
        </label>
        <Button type="submit" disabled={busy}><Search className="size-4" />查询日志</Button>
      </form>
      <p className="mt-3 text-xs text-muted-foreground">仅显示当前租户。关键执行日志保留 14 天，不含模型输入输出正文。</p>
    </div>
    <section aria-label="执行日志结果" aria-busy={busy} className="overflow-hidden rounded-xl border border-border bg-card">
      <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-3">
        <h2 className="text-sm font-semibold">执行记录</h2>
        <span className="text-xs text-muted-foreground">最新优先 · 时间按本地时区显示</span>
      </div>
      {busy ? <p role="status" className="p-6 text-sm text-muted-foreground">正在读取日志…</p>
        : error ? <p role="alert" className="p-6 text-sm text-destructive">读取日志失败：{error}</p>
        : !page?.items.length ? <p className="p-6 text-sm text-muted-foreground">当前条件下没有执行日志。可扩大时间范围，或检查任务是否在启用执行日志后运行。</p>
        : <div className="divide-y divide-border">
          {page.items.map(row => {
            const detail = row.details;
            const summary = displayValue(detail.error_code ?? detail.status ?? detail.reason ?? detail.error_type);
            const title = row.event === "worker.task_transition" && detail.status === "failed"
              ? "任务未完成" : events[row.event] ?? row.event;
            return <details key={row.id} className="group px-4 py-3 open:bg-muted/40">
              <summary className="grid cursor-pointer list-none items-start gap-2 sm:grid-cols-[140px_1fr_minmax(0,0.95fr)_24px]">
                <time dateTime={row.occurred_at} className="font-mono text-xs text-muted-foreground tabular-nums">{fmtTime(row.occurred_at)}</time>
                <span className="flex min-w-0 flex-wrap items-center gap-2 text-sm font-semibold">
                  <Pill tone={levels[row.level].tone}>{levels[row.level].label}</Pill>{title}
                  {summary && <span className="text-xs font-normal text-muted-foreground">{summary}</span>}
                </span>
                <span className="min-w-0 break-all font-mono text-xs text-muted-foreground">{row.task_id}</span>
                <ChevronDown aria-hidden className="size-4 text-muted-foreground group-open:rotate-180" />
              </summary>
              <div className="mt-3 rounded-lg border border-border bg-background px-3 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border pb-2">
                  <code>{row.event}</code><span>任务类型：<code>{row.task_kind}</code></span><span>第 {row.attempt} 次执行</span>
                  <Button variant="ghost" size="sm" onClick={() => focusTask(row.task_id)}>只看此任务</Button>
                </div>
                <dl className="grid gap-x-5 gap-y-2 pt-2 sm:grid-cols-2">
                  {Object.entries(detail).map(([key, value]) => <div key={key} className="min-w-0">
                    <dt className="text-muted-foreground">{fields[key] ?? key}</dt>
                    <dd className="break-all font-mono">{displayValue(value)}
                      {key === "retry_task_id" && typeof value === "string" && <Button variant="link" size="sm"
                        onClick={() => focusTask(value)}>查看重试</Button>}
                    </dd>
                  </div>)}
                </dl>
              </div>
            </details>;
          })}
        </div>}
      <div className="flex items-center justify-between gap-3 border-t border-border px-4 py-3 text-xs text-muted-foreground">
        <span>第 {cursors.length + 1} 页</span>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" disabled={busy || !cursors.length}
            onClick={() => setCursors(previous => previous.slice(0, -1))}>上一页</Button>
          <Button size="sm" variant="outline" disabled={busy || !!error || !page?.next_cursor}
            onClick={() => { if (page?.next_cursor) setCursors(previous => [...previous, page.next_cursor!]); }}>下一页</Button>
        </div>
      </div>
    </section>
  </div>;
}
