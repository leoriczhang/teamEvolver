import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { canViewSettingsTab, settingsTabLabels, type SettingsTab } from "@/consoleNavigation";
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
type Tab = { id: SettingsTab; content: () => ReactNode };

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
      { id: "ma", content: () => <ManagedAgentsView active canManage onboardingUser={user} /> },
      { id: "sources", content: () => <DataSourcesView active user={user} /> },
      { id: "runtime", content: () => <RuntimeIntake tenantId={tenantId} currentUserId={user?.id} /> },
    ],
    evolution: [
      { id: "policy", content: () => <EvolutionPolicy /> },
      { id: "pipeline", content: () => <EvolutionWorkspaceView active user={user} openVikingConfigured={openVikingConfigured} centralizedSettings /> },
      { id: "models", content: () => <ModelSettingsView active user={user} /> },
      { id: "replay", content: () => <ReplaySettings /> },
    ],
    tenant: [
      { id: "current", content: () => <MembersView active tenantId={tenantId} credentials={false} /> },
      { id: "tenants", content: () => <TenantsView active user={user} /> },
      { id: "users", content: () => <UsersView active user={user} /> },
    ],
  };
  const available = tabs[workspace].filter(item => canViewSettingsTab(item.id, {
    isAdmin: user?.role === "admin", isPlatform: user?.platform_role === "platform_admin", hasTenant: !!tenantId,
  }));
  const current = tab ? available.find(item => item.id === tab) : available[0];
  return <div className="mx-auto w-full max-w-[1440px]">
    <nav aria-label="本页设置" className="mx-5 mt-3 flex flex-wrap gap-2 border-b border-border pb-3">
      {available.map(item => <Button key={item.id} size="sm" variant={item.id === current?.id ? "default" : "ghost"}
        aria-current={item.id === current?.id ? "page" : undefined} onClick={() => onTab(item.id)}>
        {settingsTabLabels[item.id]}
      </Button>)}
    </nav>
    {current ? <section key={current.id} aria-label={settingsTabLabels[current.id]}>{current.content()}</section>
      : <p role="status" className="p-6 text-sm text-muted-foreground">当前身份无权管理此分区。</p>}
  </div>;
}
