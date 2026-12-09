import { Empty, Panel } from "@/components/common";
import type { SessionListState } from "@/features/sessions/hooks/useSessionList";

const number = new Intl.NumberFormat("zh-CN");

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
