import { api } from "@/api/client";
import { PaginationControls,Panel } from "@/components/common";
import { WorkspaceHero, WorkspaceMetrics } from "@/components/WorkspaceSections";
import { CircleCheck, Filter, MessagesSquare, SlidersHorizontal } from "lucide-react";
import { type SessionFilterAuditResp } from "@/features/sessions/api/client";
import SessionFiltersBar from "@/features/sessions/components/SessionFilters";
import SessionTable from "@/features/sessions/components/SessionTable";
import { useSessionList,type SessionListFilters } from "@/features/sessions/hooks/useSessionList";
import { toastErr } from "@/lib/toast";
import { useEffect,useRef,useState } from "react";

const PAGE_SIZE = 20;

export default function SessionFilterView({ active }: { active: boolean }) {
  const [stats, setStats] = useState<SessionFilterAuditResp["stats"] | null>(null);
  const [filters, setFilters] = useState<SessionListFilters>({});
  const loaded = useRef(false);

  const sessions = useSessionList({
    filters,
    pageSize: PAGE_SIZE,
    enabled: active,
  });

  // The audit stats come from the dedicated filter-audit endpoint; the session
  // list itself is the shared `/conversations` source (decision filter applies).
  useEffect(() => {
    if (!active || loaded.current) return;
    loaded.current = true;
    api<SessionFilterAuditResp>("/api/sessions/analysis")
      .then((data) => setStats(data.stats || null))
      .catch((e: any) => toastErr("加载过滤统计失败", e.message));
  }, [active]);

  const valuable = stats?.decisions?.valuable || 0;
  const chitchat = stats?.decisions?.chitchat || 0;
  const modelMode = stats?.modes?.model || 0;
  const heuristicMode = stats?.modes?.heuristic || 0;

  return (
    <div className="workspace-page">
      <WorkspaceHero icon={Filter} tone="rose" label="SESSION SCREENING" title="查看会话判别结果"
        description="按状态、价值和时间定位记录，核对哪些会话进入了进化。" />
      <WorkspaceMetrics label="会话判别统计" items={[
        { label: "总判别数", value: stats?.total ?? "—", Icon: MessagesSquare },
        { label: "进入进化", value: stats ? valuable : "—", Icon: CircleCheck },
        { label: "过滤闲聊", value: stats ? chitchat : "—", Icon: Filter },
        { label: "模型 / 规则", value: stats ? `${modelMode} / ${heuristicMode}` : "—", Icon: SlidersHorizontal },
      ]} />

      <Panel
        title="判别明细"
        count={sessions.rows ? `${sessions.total} 条` : ""}
      >
        <SessionFiltersBar value={filters} onApply={setFilters} showCase={false} />
        <SessionTable
          compact
          rows={sessions.rows}
          emptyText={sessions.error ? "加载失败：" + sessions.error : "暂无判别记录"}
        />
        <PaginationControls
          {...serverPager(sessions.page, sessions.total, sessions.rows?.length || 0)}
          onPageChange={sessions.setPage}
        />
      </Panel>
    </div>
  );
}

function serverPager(page: number, total: number, itemCount: number) {
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const currentPage = Math.min(Math.max(1, page), totalPages);
  const start = (currentPage - 1) * PAGE_SIZE;
  return {
    page: currentPage,
    totalPages,
    visiblePages: Math.min(10, totalPages),
    total,
    start,
    end: start + itemCount,
  };
}
