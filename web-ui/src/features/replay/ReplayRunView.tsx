import { api } from "@/api/client";
import { Pill } from "@/components/common";
import { WorkspaceHero } from "@/components/WorkspaceSections";
import { Button } from "@/components/ui/button";
import { BranchEvidence,EfficiencyTable } from "@/features/skills/dashboard/CandidateReplayEvidence";
import type { EvalResult,ReplayCase } from "./api/client";
import { useEffect,useState } from "react";
import { ArrowLeft, FlaskConical, RefreshCw } from "lucide-react";

type Run = {
  status: string;
  subject_id: string;
  total: number;
  completed: number;
  error_code?: string;
  result?: {
    baseline_mode?: "original_session";
    verdict?: string;
    reason?: string;
    cases?: ReplayCase[];
    efficiency?: NonNullable<EvalResult["replay"]>["efficiency"];
  };
};

function reasonLabel(reason: string) {
  const labels: Record<string, string> = {
    secondary_metrics_increased: "交互轮次持平，候选的工具调用或 Token 消耗增加。",
    branch_failure: "至少一条分支执行失败，请查看分支错误和工具轨迹。",
    metrics_unavailable: "缺少真实用量指标，暂不能比较效果。",
    interaction_turns_decreased: "候选以更少的交互轮次完成了任务。",
    baseline_checklist_incomplete: "基线分支尚未满足全部完成条件。",
    candidate_checklist_incomplete: "候选分支尚未满足全部完成条件。",
    historical_checklist: "以原会话为对照，按同一份 Checklist 核验。",
    completed: "候选已满足全部 Checklist。",
    checklist_incomplete: "候选已到轮次上限，仍有 Checklist 未满足。",
    assessment_pending: "回放已返回，部分检查项暂缺裁判所需证据。",
    checklist_evidence_unavailable: "裁判证据不足，暂不能比较效果。",
  };
  return labels[reason] || reason;
}

export default function ReplayRunView({ runId, active, onBack }: {
  runId: string; active: boolean; onBack: () => void;
}) {
  const [run, setRun] = useState<Run | null>(null);
  const [error, setError] = useState("");
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const value = await api<Run>(`/api/replays/skill/${encodeURIComponent(runId)}`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setRun(value); setError("");
        if (["queued", "running", "retry_wait"].includes(value.status)) timer = setTimeout(load, 3000);
      } catch (e: any) {
        if (!controller.signal.aborted) setError(e.message);
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [active, runId, tick]);
  return <div className="workspace-page">
    <WorkspaceHero icon={FlaskConical} label="REPLAY RUN" title={run?.result?.baseline_mode === "original_session"
      ? "Skill 回放（原会话 vs 候选）" : "Skill A/B 回放"}
      description="按用例比较基线和候选的执行结果、轨迹与验收。"
      actions={<>
        <Button variant="outline" size="sm" onClick={onBack}><ArrowLeft aria-hidden="true" className="size-4" />返回数据集</Button>
        <Button variant="outline" size="sm" onClick={() => setTick(t => t + 1)}><RefreshCw aria-hidden="true" className="size-4" />刷新回放</Button>
      </>} />
    <section className="workspace-panel p-4">
      <h3 className="text-sm font-semibold">运行摘要</h3>
      <p className="mt-1 break-all text-xs text-muted-foreground">{runId}</p>
      {run && <div className="mt-3 flex flex-wrap items-center gap-3 text-xs">
        <Pill tone={run.status === "succeeded" ? "green" : run.status === "failed" ? "red" : "blue"}>
          {run.status === "succeeded" ? "执行完成" : run.status === "running" ? "运行中" : run.status}
        </Pill>
        <span>{run.subject_id} · {run.completed}/{run.total} Case</span>
        {run.result?.verdict && <span>效果结论：{run.result.verdict === "accept" ? "通过"
          : run.result.verdict === "reject" ? "未通过" : "无法确定"}</span>}
      </div>}
      {run?.result?.reason && <p className="mt-2 text-xs text-muted-foreground">{reasonLabel(run.result.reason)}</p>}
      {run?.error_code === "ma_replay_waiting" ? <p className="mt-2 text-xs text-muted-foreground">
        回放在后台继续，每 10 分钟检查一次。
      </p> : run?.error_code === "replay_capacity_unavailable" ? <p className="mt-2 text-xs text-muted-foreground">
        等待回放容量，任务会自动继续，不占用运行位置。
      </p> : run?.error_code && <p className="mt-2 text-xs text-destructive">{run.error_code}</p>}
      {error && <p role="alert" className="mt-2 text-xs text-destructive">{error}</p>}
      {!run && !error && <p className="mt-3 text-sm text-muted-foreground">正在读取回放记录…</p>}
    </section>
    {run?.result?.cases?.map((pair, index) => <section key={pair.case_id || index}
      className="workspace-panel overflow-hidden">
      <div className="workspace-panel-heading"><h3>用例 {index + 1}</h3></div>
      <div className="space-y-3 p-3">
      <EfficiencyTable efficiency={run.result?.efficiency} original={pair.baseline?.source === "original_session"} />
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        <BranchEvidence title="A · 基线" branch={pair.baseline} />
        <BranchEvidence title="B · 候选" branch={pair.candidate} />
      </div>
      </div>
    </section>)}
  </div>;
}
