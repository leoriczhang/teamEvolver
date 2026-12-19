import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import type { SettingsTab } from "@/consoleNavigation";
import type { UserProfile } from "@/features/admin/api/client";
import ModelSettingsView from "@/features/admin/ModelSettingsView";
import UsersView from "@/features/admin/UsersView";
import ManagedAgentsView from "@/features/ma/ManagedAgentsView";
import DataSourcesView from "@/features/sessions/DataSourcesView";
import EvolutionWorkspaceView from "@/features/skills/EvolutionWorkspaceView";
import MembersView from "@/features/tenants/MembersView";
import TenantsView from "@/features/tenants/TenantsView";
import EvolutionPolicy from "./EvolutionPolicy";
import ReplaySettings from "./ReplaySettings";
import RuntimeIntake from "./RuntimeIntake";

type Workspace = "session" | "evolution" | "tenant";
type Tab = { id: SettingsTab; label: string; content: () => ReactNode };

export default function SettingsWorkspace({ workspace, tab, onTab, user, tenantId, openVikingConfigured }: {
  workspace: Workspace;
  tab?: SettingsTab;
  onTab: (tab: SettingsTab) => void;
  user?: UserProfile | null;
  tenantId: string;
  openVikingConfigured: boolean;
}) {
  const tabs: Record<Workspace, Tab[]> = {
    session: [
      { id: "ma", label: "MA 自动采集", content: () => <ManagedAgentsView active canManage onboardingUser={user} /> },
      { id: "sources", label: "数据源拉取", content: () => <DataSourcesView active user={user} /> },
      { id: "runtime", label: "Runtime 主动上报", content: () => <RuntimeIntake tenantId={tenantId} currentUserId={user?.id} /> },
    ],
    evolution: [
      { id: "policy", label: "运行策略", content: () => <EvolutionPolicy /> },
      { id: "pipeline", label: "进化链路", content: () => <EvolutionWorkspaceView active user={user} openVikingConfigured={openVikingConfigured} centralizedSettings /> },
      { id: "models", label: "进化模型", content: () => <ModelSettingsView active user={user} /> },
      { id: "replay", label: "回放与发布", content: () => <ReplaySettings /> },
    ],
    tenant: [
      ...(user?.role === "admin" && tenantId
        ? [{ id: "current" as const, label: "当前租户", content: () => <MembersView active tenantId={tenantId} credentials={false} /> }] : []),
      ...(user?.platform_role === "platform_admin" ? [
        { id: "tenants" as const, label: "平台 · 租户", content: () => <TenantsView active user={user} /> },
        { id: "users" as const, label: "平台 · 用户", content: () => <UsersView active user={user} /> },
      ] : []),
    ],
  };
  const available = tabs[workspace];
  const current = tab ? available.find(item => item.id === tab) : available[0];
  return <div className="mx-auto w-full max-w-[1440px]">
    <nav aria-label="本页设置" className="mx-5 mt-3 flex flex-wrap gap-2 border-b border-border pb-3">
      {available.map(item => <Button key={item.id} size="sm" variant={item.id === current?.id ? "default" : "ghost"}
        aria-current={item.id === current?.id ? "page" : undefined} onClick={() => onTab(item.id)}>
        {item.label}
      </Button>)}
    </nav>
    {current ? <section key={current.id} aria-label={current.label}>{current.content()}</section>
      : <p role="status" className="p-6 text-sm text-muted-foreground">当前身份无权管理此分区。</p>}
  </div>;
}
