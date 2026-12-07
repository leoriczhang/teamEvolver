import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { maPromptRuns, startMAJob, type MAPromptRun } from "./api/client";
import { maTime } from "./ReleaseHistory";

const labels: Record<string, string> = {
  candidate: "待审阅候选", no_change: "无需改动", no_baseline: "未读到可优化的 System Prompt",
  insufficient_evidence: "含有效 Prompt 快照的独立会话不足",
  queued: "排队中", running: "生成中", retry_wait: "等待重试", failed: "生成失败", cancelled: "已取消",
};
const pending = new Set(["queued", "running", "retry_wait", "waiting_external", "reconciling"]);

export default function PromptEvolution({ connectionId, enabled, automatic }: {
  connectionId: string; enabled: boolean; automatic: boolean;
}) {
  const [runs, setRuns] = useState<MAPromptRun[]>();
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const read = () => void maPromptRuns(connectionId, controller.signal).then(result => {
      if (!controller.signal.aborted) { setRuns(result.runs); setError(""); }
    }).catch(e => { if (!controller.signal.aborted) setError(String(e.message || e)); });
    read();
    const timer = setInterval(read, 5000);
    return () => { controller.abort(); clearInterval(timer); };
  }, [connectionId, refresh]);

  async function generate() {
    setSubmitting(true);
    setError("");
    try { await startMAJob(connectionId, "prompt-evolution"); setRefresh(value => value + 1); }
    catch (e) { setError(e instanceof Error ? e.message : "任务受理失败"); }
    finally { setSubmitting(false); }
  }

  return <div className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <p className="text-sm text-muted-foreground">用真实会话审视入口 Agent 的流程、Skill 分工和交付规则。候选生成后供审阅，当前版本继续运行。</p>
      <Button size="sm" disabled={!enabled || submitting || !!runs?.some(run => pending.has(run.job_status))}
        onClick={() => void generate()}>生成 Prompt 候选</Button>
    </div>
    <p className="text-xs text-muted-foreground">{automatic
      ? "此连接已接入 Prompt 进化，自动生成随租户的 Skill 进化策略运行。"
      : "此连接未开启自动生成，可手动生成候选。"}</p>
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    {!runs?.length && !error && <p className="text-sm text-muted-foreground">{runs ? "暂无进化记录" : "正在加载…"}</p>}
    {runs?.map(run => {
      const { result } = run;
      const status = result?.status || run.job_status;
      return <details key={run.job_id} className="rounded-lg border p-3">
        <summary className="cursor-pointer text-sm font-medium">{labels[status] || status} · {maTime(run.created_at)}
          {result?.base_version ? ` · 基线 v${result.base_version}` : ""}</summary>
        <div className="mt-3 space-y-3 text-sm">
          {result && <p className="break-all text-xs text-muted-foreground">{result.agent_id} · {result.sources.length} 个独立会话</p>}
          {run.error_code && <p className="text-xs text-destructive">{run.error_code}</p>}
          {result?.summary && <p>{result.summary}</p>}
          {result?.edits?.map((edit, index) => <div key={index} className="space-y-2 rounded-lg border p-3">
            <p className="font-medium">{edit.reason}</p>
            <div className="grid gap-2 md:grid-cols-2">{[["原文", edit.before], ["建议", edit.after]].map(([title, body]) =>
              <div key={title} className="min-w-0 rounded bg-muted p-2">
                <p className="mb-1 text-xs font-semibold">{title}</p>
                <pre className="whitespace-pre-wrap break-words text-xs">{body}</pre>
              </div>)}</div>
            {edit.evidence.map((item, evidenceIndex) => <p key={evidenceIndex} className="break-words text-xs text-muted-foreground">
              <code>{item.session_id}</code>：「{item.quote}」</p>)}
          </div>)}
        </div>
      </details>;
    })}
  </div>;
}
