import { useCallback, useEffect, useMemo, useState } from "react";
import { ChevronDown, ChevronRight, Folder, FolderOpen } from "lucide-react";
import { api } from "@/api/client";
import { AgentRuntimeMark, agentRuntimeLabel } from "@/components/AgentRuntimeMark";
import { Panel, Pill } from "@/components/common";
import { Button } from "@/components/ui/button";
import { fmtTime } from "@/lib/format";

type AgentConnection = {
  user_id: string;
  display_name: string;
  tenant_role: string;
  status: string;
  runtime: string;
  username: string;
  machine?: string;
  project?: string;
  connected_at?: string;
  last_seen_at?: string;
};

type ConnectionsResponse = { agents: AgentConnection[]; count: number };

type UserGroup = {
  userId: string;
  displayName: string;
  tenantRole: string;
  agents: AgentConnection[];
  lastSeen: string;
};

function groupByUser(agents: AgentConnection[], currentUserId?: string): UserGroup[] {
  const groups = new Map<string, UserGroup>();
  for (const agent of agents) {
    let group = groups.get(agent.user_id);
    if (!group) {
      group = {
        userId: agent.user_id,
        displayName: agent.display_name || agent.user_id,
        tenantRole: agent.tenant_role,
        agents: [],
        lastSeen: "",
      };
      groups.set(agent.user_id, group);
    }
    group.agents.push(agent);
    if ((agent.last_seen_at || "") > group.lastSeen) group.lastSeen = agent.last_seen_at || "";
  }
  for (const group of groups.values()) {
    group.agents.sort((left, right) =>
      (left.machine || "").localeCompare(right.machine || "")
      || left.runtime.localeCompare(right.runtime)
      || left.username.localeCompare(right.username));
  }
  return [...groups.values()].sort((left, right) => {
    if (currentUserId) {
      if (left.userId === currentUserId) return -1;
      if (right.userId === currentUserId) return 1;
    }
    return right.lastSeen.localeCompare(left.lastSeen) || left.userId.localeCompare(right.userId);
  });
}

function defaultExpanded(groups: UserGroup[], currentUserId?: string): Set<string> {
  if (currentUserId && groups.some(group => group.userId === currentUserId)) {
    return new Set([currentUserId]);
  }
  return new Set(groups.length ? [groups[0].userId] : []);
}

function userLabel(userId: string, displayName: string) {
  return displayName && displayName !== userId ? `${displayName}（${userId}）` : userId;
}

function machineLabel(agent: AgentConnection) {
  return agent.machine || "未上报机器";
}

export default function ConnectedAgents({ tenantId, currentUserId, mine = false }: {
  tenantId: string; currentUserId?: string; mine?: boolean;
}) {
  const [agents, setAgents] = useState<AgentConnection[]>([]);
  const [expandedUsers, setExpandedUsers] = useState<Set<string> | null>(null);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState("");

  const refresh = useCallback(async () => {
    if (!tenantId) return;
    setLoading(true);
    setMessage("");
    try {
      const data = await api<ConnectionsResponse>(mine ? "/api/agent-connections?mine=true" : "/api/agent-connections");
      const rows = data.agents || [];
      setAgents(rows);
      setExpandedUsers(previous => previous ?? defaultExpanded(groupByUser(rows, currentUserId), currentUserId));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "读取已接入的智能体失败。");
    } finally {
      setLoading(false);
    }
  }, [tenantId, currentUserId, mine]);

  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => { setExpandedUsers(null); }, [tenantId, currentUserId]);

  const groups = useMemo(() => groupByUser(agents, currentUserId), [agents, currentUserId]);

  function toggleUser(userId: string) {
    setExpandedUsers(previous => {
      const next = new Set(previous ?? []);
      if (next.has(userId)) next.delete(userId);
      else next.add(userId);
      return next;
    });
  }

  return <Panel title="已接入的智能体" extra={
    <Button variant="outline" size="sm" onClick={() => void refresh()} disabled={loading}>
      {loading ? "刷新中…" : "刷新"}
    </Button>
  }>
    <div className="space-y-3 p-4">
      <p className="text-sm text-muted-foreground">通过 <code>te-connect</code> Skill 接入的智能体按用户分组，可查看其类型、来源机器和最近接入时间。</p>
      {message && <p role="status" className="text-sm text-muted-foreground">{message}</p>}
      {!loading && !message && agents.length === 0 && <div className="rounded-xl border border-dashed p-6 text-center text-sm text-muted-foreground">
        暂无已接入的智能体。在智能体中安装 <code>te-connect</code> Skill 并完成配置后，就会显示在这里。
      </div>}
      {groups.length > 0 && <div className="space-y-3" aria-label="已接入的智能体列表">
        {groups.map(group => {
          const open = expandedUsers?.has(group.userId) ?? false;
          const machines = new Set(group.agents.map(agent => agent.machine || "").filter(Boolean));
          return <section key={group.userId} className="overflow-hidden rounded-xl border bg-card/60 shadow-sm">
            <button type="button" aria-expanded={open} onClick={() => toggleUser(group.userId)}
              className="flex w-full items-center gap-3 px-3 py-2.5 text-left transition-colors hover:bg-muted/50">
              {open ? <ChevronDown size={15} aria-hidden="true" /> : <ChevronRight size={15} aria-hidden="true" />}
              {open ? <FolderOpen size={17} className="shrink-0 text-accent" aria-hidden="true" />
                : <Folder size={17} className="shrink-0 text-muted-foreground" aria-hidden="true" />}
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-semibold">{userLabel(group.userId, group.displayName)}</span>
                <span className="block text-xs text-muted-foreground">
                  {group.agents.length} 个智能体{machines.size > 0 ? ` · ${machines.size} 台机器` : ""}
                  {group.lastSeen ? ` · 最近接入 ${fmtTime(group.lastSeen)}` : ""}
                </span>
              </span>
              <Pill tone={group.tenantRole === "tenant_admin" ? "blue" : "gray"}>
                {group.tenantRole === "tenant_admin" ? "租户管理员" : "成员"}
              </Pill>
            </button>
            {open && <div className="grid gap-3 border-t p-3 sm:grid-cols-2 xl:grid-cols-3">
              {group.agents.map(agent => (
                <article key={`${agent.user_id}:${agent.runtime}:${agent.machine || ""}:${agent.username}`}
                  className="flex items-start gap-3 rounded-xl border bg-card/70 p-3 shadow-sm transition-shadow hover:shadow-md">
                  <AgentRuntimeMark runtime={agent.runtime} />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-sm font-semibold">{agentRuntimeLabel(agent.runtime)}</h3>
                      <Pill tone={agent.status === "active" ? "green" : "gray"}>{agent.status === "active" ? "已接入" : agent.status}</Pill>
                    </div>
                    <dl className="mt-2 space-y-1 text-xs text-muted-foreground">
                      <div className="flex gap-1"><dt>机器</dt><dd className="truncate text-foreground">{machineLabel(agent)}</dd></div>
                      <div className="flex gap-1"><dt>用户名</dt><dd className="truncate text-foreground">{agent.username}</dd></div>
                      {agent.project && <div className="flex gap-1"><dt>项目</dt><dd className="truncate text-foreground">{agent.project}</dd></div>}
                      <div className="flex gap-1"><dt>最近接入</dt><dd className="text-foreground">{agent.last_seen_at ? fmtTime(agent.last_seen_at) : "—"}</dd></div>
                    </dl>
                  </div>
                </article>
              ))}
            </div>}
          </section>;
        })}
      </div>}
    </div>
  </Panel>;
}
