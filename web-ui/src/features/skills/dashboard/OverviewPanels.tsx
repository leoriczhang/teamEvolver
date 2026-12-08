import { Activity, ArrowUpRight, Box, FileDiff, Layers, MessagesSquare } from "lucide-react";
import { Empty, PaginationControls, Panel, Pill } from "@/components/common";
import { Button } from "@/components/ui/button";
import type { EvalResult } from "@/features/replay/api/client";
import type { SessionListState } from "@/features/sessions/hooks/useSessionList";
import type { Candidate } from "@/features/skills/api/client";
import { candidateExperiencePaths, EXPERIENCE_PREFIX } from "@/features/skills/experiencePaths";
import { candidateBaseline } from "@/features/skills/provenance";

const number = new Intl.NumberFormat("zh-CN");

export function OverviewMetrics({ sessions, filtered, skills, candidates, running }: {
  sessions?: number;
  filtered: boolean;
  skills?: number;
  candidates?: number;
  running: string;
}) {
  const metrics = [
    { label: filtered ? "筛选会话" : "已入库会话", value: sessions, subtitle: filtered ? "当前筛选范围" : "当前租户", icon: MessagesSquare, tone: "lavender" },
    { label: "已注册 Skill", value: skills, subtitle: "当前 Skill 连接", icon: Layers, tone: "sage" },
    { label: "待发布候选", value: candidates, subtitle: "等待评审或验证", icon: FileDiff, tone: "honey" },
    { label: "运行状态", value: running, subtitle: "Skill 进化服务", icon: Activity, tone: "rose" },
  ];
  return <dl className="workspace-metrics" aria-label="运行指标">
    {metrics.map(({ label, value, icon: Icon, subtitle, tone }) => <div key={label}>
      <span className={`workspace-icon workspace-${tone}`} aria-hidden="true"><Icon size={18} /></span>
      <div><dt>{label}</dt><dd>{typeof value === "number" ? number.format(value) : value ?? "—"}</dd><small>{subtitle}</small></div>
    </div>)}
  </dl>;
}

function Distribution({ title, segments }: {
  title: string; segments: Array<{ label: string; value: number; tone: string }>;
}) {
  const total = segments.reduce((sum, item) => sum + item.value, 0);
  return <div className="overview-distribution">
    <h3>{title}</h3>
    <div className="overview-bar" aria-hidden="true">
      {segments.filter(item => item.value > 0).map(item =>
        <span key={item.label} className={`workspace-${item.tone}`} style={{ flexGrow: item.value / total }} />)}
    </div>
    <ul>{segments.map(item => <li key={item.label}>
      <i aria-hidden="true" className={`workspace-${item.tone}`} />{item.label}<b>{number.format(item.value)}</b>
    </li>)}</ul>
  </div>;
}

export function OverviewAnalysis({ sessions }: { sessions: SessionListState }) {
  const stats = sessions.stats;
  const scored = stats ? stats.good + stats.bad : 0;
  return <Panel title="会话分析" className="overview-analysis" extra={<span className="workspace-caption">当前筛选范围</span>}>
    {stats ? <div className="overview-analysis-body">
      <div className="overview-score">
        <span>已评估比例</span>
        <strong>{stats.total > 0 ? `${(100 * scored / stats.total).toFixed(1)}%` : "—"}</strong>
        <p>{number.format(scored)} / {number.format(stats.total)} 条有评估结论</p>
        {sessions.error && <p>暂未刷新，显示最近一次统计</p>}
      </div>
      <Distribution title="案例评估" segments={[
        { label: "Good", value: stats.good, tone: "lavender" },
        { label: "Bad", value: stats.bad, tone: "rose" },
        { label: "未评估", value: Math.max(0, stats.total - scored), tone: "neutral" },
      ]} />
      <Distribution title="价值判别" segments={[
        { label: "有价值", value: stats.valuable, tone: "sage" },
        { label: "闲聊", value: stats.chitchat, tone: "honey" },
        { label: "未判别", value: Math.max(0, stats.total - stats.valuable - stats.chitchat), tone: "neutral" },
      ]} />
    </div> : <Empty>{sessions.loading ? "正在读取会话统计…" : "当前没有可用的会话统计。"}</Empty>}
  </Panel>;
}

function CandidateState({ candidate, evaluation, busy }: { candidate: Candidate; evaluation?: EvalResult; busy: boolean }) {
  if (busy) return <Pill tone="amber">{candidate.publication_pending ? "发布中…" : candidate.replay_progress
    ? `评估中 ${candidate.replay_progress.completed}/${candidate.replay_progress.total}` : "评估中…"}</Pill>;
  if (candidate.operation_error) return <Pill tone="red">{candidate.operation_error.phase === "publish" ? "发布失败" : "评估任务失败"}</Pill>;
  if (!evaluation) return <Pill tone="gray">待评估</Pill>;
  const replay = evaluation.replay;
  return <Pill tone={replay?.error ? "amber" : "blue"}>{replay?.error
    ? replay.validation_method === "candidate_execution" ? "候选执行失败" : "回放失败"
    : "评估结束"}</Pill>;
}

function CandidateVerdict({ evaluation }: { evaluation: EvalResult }) {
  const replay = evaluation.replay;
  if (replay?.validation_method === "experience_review") return <Pill tone="amber">历史结果 · 未回放</Pill>;
  if (replay?.validation_method === "experience_only") return <Pill tone={evaluation.recommended_publish ? "green" : "red"}>
    {evaluation.recommended_publish ? "经验检查通过" : "经验检查未通过"}</Pill>;
  if (replay?.validation_method === "candidate_execution") return <Pill tone="blue">候选执行验证 · 未对比</Pill>;
  if (replay?.ab_verdict === "accept" && (replay.ab_completed ?? 0) > 0) return <Pill tone="green">指标改善</Pill>;
  if (replay?.verdict === "inconclusive") return <Pill tone="amber">无法确定</Pill>;
  if (replay?.verdict === "reject") return <Pill tone="red">未通过</Pill>;
  return <Pill tone="amber">未形成 A/B 结论</Pill>;
}

export function OverviewQueue({ candidates, evaluations, evaluating, pager, canManage, onPage, onOpen, onEvaluate, onReject }: {
  candidates: Candidate[];
  evaluations: Record<string, EvalResult>;
  evaluating: Record<string, boolean>;
  pager: Omit<Parameters<typeof PaginationControls>[0], "onPageChange">;
  canManage: boolean;
  onPage: (page: number) => void;
  onOpen: (id: string) => void;
  onEvaluate: (id: string) => void;
  onReject: (id: string) => void;
}) {
  return <Panel title="待发布候选" count={`${pager.total} 个`} className="overview-queue">
    {!candidates.length ? <Empty>暂无待发布候选</Empty> : <>
      <ul className="overview-queue-list">
        {candidates.map(candidate => {
          const { job_id: id } = candidate;
          const evaluation = evaluations[id] ?? candidate.evaluation;
          const busy = evaluating[id] || candidate.review_status === "validating";
          const paths = candidateExperiencePaths(candidate);
          return <li key={id} className="overview-queue-card">
            <div className="overview-queue-heading">
              <span className="workspace-icon workspace-honey" aria-hidden="true"><Box size={15} /></span>
              <div className="min-w-0">
                <h3>{candidate.skill_name ?? candidate.candidate_skill_name ?? id}</h3>
                <p>{candidateBaseline(candidate)}{candidate.proposed_action ? ` · ${candidate.proposed_action}` : ""}</p>
              </div>
            </div>
            <div className="flex flex-wrap gap-1.5">
              <CandidateState candidate={candidate} evaluation={evaluation} busy={busy} />
              {!busy && evaluation && <CandidateVerdict evaluation={evaluation} />}
            </div>
            {!!paths.length && <p className="overview-queue-paths">
              <b>经验 Markdown · {paths.length}</b>{paths.map(path => path.slice(EXPERIENCE_PREFIX.length)).join("、")}
            </p>}
            <div className="overview-queue-actions">
              <Button variant="outline" size="sm" onClick={() => onOpen(id)}>
                {canManage ? "查看回放并发布" : "查看候选"}<ArrowUpRight aria-hidden="true" className="size-3.5" />
              </Button>
              {canManage && <><Button variant="ghost" size="sm" disabled={busy} onClick={() => onEvaluate(id)}>重新评估</Button>
                <Button variant="ghost" size="sm" className="text-destructive" onClick={() => onReject(id)}>驳回</Button></>}
            </div>
          </li>;
        })}
      </ul>
      <PaginationControls {...pager} onPageChange={onPage} />
    </>}
  </Panel>;
}
