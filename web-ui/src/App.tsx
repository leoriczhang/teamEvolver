import { api,getActiveTenantId,setActiveTenantId,setTenantHeaderAllowed } from "@/api/client";
import { PageHeader } from "@/components/common";
import ConsoleSearch from "@/components/ConsoleSearch";
import ConsoleSidebarNavigation from "@/components/ConsoleSidebarNavigation";
import { canViewSettingsTab, navSections, useConsoleLocation, type ViewKey } from "@/consoleNavigation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Toaster } from "@/components/ui/sonner";
import { type AuthStatus,type UserProfile } from "@/features/admin/api/client";
import IdentityAuditView from "@/features/admin/IdentityAuditView";
import { LoginGate } from "@/features/admin/LoginGate";
import { type SharingConfig } from "@/features/operations/api/client";
import HealthView from "@/features/operations/HealthView";
import ObservabilityView from "@/features/operations/ObservabilityView";
import TaskLogsView from "@/features/operations/TaskLogsView";
import OpenVikingWorkspaceView from "@/features/platform-docs/OpenVikingWorkspaceShell";
import PlatformAssetsView from "@/features/platform-docs/PlatformAssetsView";
import DatasetsView from "@/features/replay/DatasetsView";
import SessionFilterView from "@/features/sessions/SessionFilterView";
import AuditView from "@/features/skills/AuditView";
import CandidateReviewView from "@/features/skills/CandidateReviewView";
import CandidateReplayHistory from "@/features/replay/CandidateReplayHistory";
import ConsoleHome from "@/features/skills/ConsoleHome";
import DashboardView from "@/features/skills/DashboardView";
import DailyEvolutionReportView from "@/features/skills/DailyEvolutionReportView";
import EvolutionCalendarView from "@/features/skills/EvolutionCalendarView";
import ExperienceLibraryView from "@/features/skills/ExperienceLibraryView";
import SkillsView from "@/features/skills/SkillsView";
import PromptEvolution from "@/features/skills/PromptEvolution";
import type { CalendarEvent } from "@/features/skills/calendarEvents";
import { type TenantsResp } from "@/features/tenants/api/client";
import SettingsWorkspace from "@/features/settings/SettingsWorkspace";
import MyAgents from "@/features/settings/MyAgents";
import { hasOpenVikingConfiguration } from "@/lib/sharing";
import { toastErr,toastOk } from "@/lib/toast";
import { cn } from "@/lib/utils";
import KnowledgeBaseMiningView from "@knowledge-miner/KnowledgeBaseMiningView";
import MiningView, { type MinePage } from "@skill-miner/MiningView";
import { Building2,ChevronRight,ChevronsUpDown,Layers,LogOut,PanelLeft,RefreshCw } from "lucide-react";
import { useCallback,useEffect,useRef,useState,type ReactNode } from "react";

type MiningViewKey = "mine-overview" | "mine-sources" | "mine-jobs";
type StandaloneViewKey = Exclude<ViewKey, MiningViewKey | "home" | "dashboard" | "skills" | "evolution-calendar"
  | "candidates" | "publications" | "replay-history" | "evolution-audit" | "filter-audit"
  | "session-settings" | "evolution-settings" | "tenant-settings" | "task-logs">;
const MINE_PAGES: { key: MiningViewKey; page: MinePage }[] = [
  { key: "mine-overview", page: "overview" },
  { key: "mine-sources", page: "sources" },
  { key: "mine-jobs", page: "jobs" },
];

type StandalonePageConfig = {
  key: StandaloneViewKey;
  title: string;
  description: ReactNode;
  badge: string;
  scope?: "global" | "tenant";
  requiresOpenViking?: boolean;
  render: (props: {
    active: boolean;
    user?: UserProfile | null;
    openVikingConfigured: boolean;
    openVikingConfigChecked: boolean;
    onSharingConfigChange: (config: SharingConfig) => void;
    onNavigate: (view: ViewKey) => void;
    activeTenantId?: string;
  }) => ReactNode;
};

const STANDALONE_PAGES: StandalonePageConfig[] = [
  {
    key: "my-agents", title: "我的 Agent", description: "把本机 Agent 连接到当前租户，查看我的接入记录。",
    badge: "个人接入", scope: "tenant",
    render: ({ activeTenantId, user }) => <MyAgents tenantId={activeTenantId!} userId={user!.id} />,
  },
  {
    key: "system-prompt-evolution", title: "System Prompt 进化",
    description: "查看 Agent 职责与默认交付的改动，或在保留原有要求的前提下规范 Prompt。",
    badge: "Agent 进化", scope: "tenant",
    render: ({ active }) => <PromptEvolution active={active} />,
  },
  {
    key: "daily-evolution-report", title: "进化日报", description: "按天查看当前租户的有效轨迹、Skill Prompt 改动、验证和发布。",
    badge: "Skill Evolution", scope: "tenant",
    render: ({ activeTenantId }) => <DailyEvolutionReportView tenantId={activeTenantId || ""} />,
  },
  {
    key: "identity-audit", title: "权限审计", description: "查看平台访问、成员和身份变更记录。",
    badge: "平台治理", scope: "global",
    render: ({ active }) => <IdentityAuditView active={active} />,
  },
  {
    key: "mine-knowledge-base",
    title: "知识库挖掘",
    description: null,
    badge: "OpenViking Compile",
    scope: "tenant",
    requiresOpenViking: true,
    render: ({ active, openVikingConfigured, openVikingConfigChecked, onNavigate }) =>
      openVikingConfigChecked && !openVikingConfigured ? (
        <OpenVikingRequiredNotice onConfigure={() => onNavigate("health")} />
      ) : openVikingConfigured ? (
        <KnowledgeBaseMiningView active={active} />
      ) : null,
  },
  {
    key: "datasets",
    title: "数据集",
    description: "从 Session 保存数据集，管理、导出并批量重回放验证。",
    badge: "重回放验证",
    scope: "tenant",
    render: ({ active }) => <DatasetsView active={active} />,
  },
  {
    key: "observability",
    title: "链路观测",
    description: "",
    badge: "全局",
    scope: "global",
    render: ({ active, user }) => <ObservabilityView active={active} user={user} />,
  },
  {
    key: "memory-library",
    title: "记忆库",
    description: "浏览和维护 Agent 的个人记忆与团队记忆。",
    badge: "OpenViking",
    scope: "tenant",
    render: ({ active, user }) => <OpenVikingWorkspaceView active={active} user={user} library="memory" />,
  },
  {
    key: "experience-library",
    title: "经验库",
    description: "按 Skill 阅读已发布的经验，或查看将随 Skill 候选一起发布的内容。",
    badge: "Skill 参考",
    scope: "tenant",
    render: ({ active, activeTenantId, user }) => <ExperienceLibraryView key={activeTenantId}
      active={active} canManage={user?.role === "admin"} />,
  },
  {
    key: "resource-library",
    title: "资源库",
    description: "浏览 Agent 的个人资源与团队资源。",
    badge: "OpenViking",
    scope: "tenant",
    render: ({ active, user }) => <OpenVikingWorkspaceView active={active} user={user} library="resources" />,
  },
  {
    key: "platform",
    title: "平台资产",
    description: "自进化平台自己的存储：会话队列、候选技能、验证任务、记忆变更与 Skill Lab 等中间产物，Agent 无法引用，仅供平台运行与排查。",
    badge: "平台内部",
    scope: "tenant",
    render: ({ active }) => <PlatformAssetsView active={active} />,
  },
  {
    key: "health",
    title: "运行状态",
    description: "汇总服务、存储、模型、Agent、用户和技能状态，定位平台运行问题。",
    badge: "平台治理",
    scope: "tenant",
    render: ({ active, user, onSharingConfigChange, activeTenantId }) => (
      <HealthView
        active={active}
        user={user}
        onSharingConfigChange={onSharingConfigChange}
        activeTenantId={activeTenantId}
      />
    ),
  },
];

export default function App() {
  const [{ view, candidate: candidateId, replayRun, candidateScope, settingsTab, taskLogId, skillTab, skillSelection }, navigate] = useConsoleLocation();
  const [mineInputDir, setMineInputDir] = useState("");
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [authCheckFailed, setAuthCheckFailed] = useState(false);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const [refreshingLogin, setRefreshingLogin] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [openVikingConfigured, setOpenVikingConfigured] = useState(false);
  // False until /api/sharing-config answers: gates the "未配置" badge and the
  // placeholder page so neither flashes before the config is actually known.
  const [openVikingConfigChecked, setOpenVikingConfigChecked] = useState(false);
  // ---- Tenant context (multi-tenancy plan §4.1) ----
  // Tenant switches reload the app (see switchTenant), so plain state read at
  // mount is enough; there is no in-place mutation to track.
  const [activeTenantId, setCurrentTenant] = useState(() => getActiveTenantId());
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const mainRef = useRef<HTMLElement>(null);

  useEffect(() => {
    if (mainRef.current) mainRef.current.scrollTop = 0;
  }, [view, candidateId, replayRun, settingsTab, skillTab]);

  function openCalendarEvent(event: CalendarEvent) {
    if (event.kind === "replay") navigate("replay-history", { replayRun: event.id });
    else if (event.kind === "publication") navigate("publications", { candidate: event.id });
    else if (event.kind === "candidate") navigate("candidates", { candidate: event.id, candidateScope: event.processed ? "processed" : undefined });
  }

  const refreshAuth = useCallback(async (silent = false) => {
    setCheckingAuth(true);
    setAuthCheckFailed(false);
    try {
      const status = await api<AuthStatus>("/api/auth/status");
      if (status.active_tenant_id) {
        setActiveTenantId(status.active_tenant_id);
        setCurrentTenant(status.active_tenant_id);
      }
      setAuth(status);
      return status;
    } catch (e: any) {
      setAuthCheckFailed(true);
      // The backend shares one event loop with the evolution cycle; under
      // load a quick auth-status check can time out.  Don't scare the user
      // with a toast on the initial page load — only surface the error when
      // they explicitly click "刷新登录信息".
      if (!silent) {
        const isTimeout = e?.status === undefined && /超时|Timeout|Abort/i.test(e?.message || "");
        toastErr(isTimeout ? "登录状态检查超时，服务可能繁忙" : "登录状态检查失败", e.message);
      }
      return null;
    } finally {
      setCheckingAuth(false);
    }
  }, []);

  useEffect(() => {
    refreshAuth(true);
  }, [refreshAuth]);

  useEffect(() => {
    const refresh = () => void refreshAuth(true);
    window.addEventListener("console-auth-changed", refresh);
    window.addEventListener("focus", refresh);
    const timer = window.setInterval(refresh, 60_000);
    return () => {
      window.removeEventListener("console-auth-changed", refresh);
      window.removeEventListener("focus", refresh);
      window.clearInterval(timer);
    };
  }, [refreshAuth]);

  useEffect(() => {
    // A failed request says nothing about the session. Keep the restoration
    // gate open and retry; only a successful status response can show login.
    if (auth || checkingAuth || !authCheckFailed) return;
    const timer = window.setTimeout(() => void refreshAuth(true), 5000);
    return () => window.clearTimeout(timer);
  }, [auth, checkingAuth, authCheckFailed, refreshAuth]);

  const applySharingConfig = useCallback((config: SharingConfig) => {
    setOpenVikingConfigured(hasOpenVikingConfiguration(config));
  }, []);

  useEffect(() => {
    if (!auth?.authenticated || !auth.active_tenant_id) {
      setOpenVikingConfigured(false);
      setOpenVikingConfigChecked(false);
      return;
    }
    let cancelled = false;
    api<SharingConfig>("/api/sharing-config")
      .then((config) => {
        if (!cancelled) {
          applySharingConfig(config);
          setOpenVikingConfigChecked(true);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setOpenVikingConfigured(false);
          setOpenVikingConfigChecked(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [auth?.authenticated, auth?.active_tenant_id, applySharingConfig]);

  // Tenant header injection is only valid for admin console sessions; keep
  // the client-side gate in sync with the authenticated identity.
  const isAdmin = auth?.user?.role === "admin";
  const isPlatform = auth?.user?.platform_role === "platform_admin";
  const hasTenant = !!auth?.active_tenant_id;
  const canManageMining = auth?.user?.tenant_role === "tenant_admin" || isPlatform;
  const tenants = auth?.available_tenants || [];
  const canView = (key: ViewKey) => {
    const item = navSections.flatMap(s => s.items).find(i => i.key === key);
    if (key === "my-agents") return hasTenant && !!auth?.user?.tenant_role;
    if (key === "tenant-settings") return isPlatform || (hasTenant && isAdmin);
    if (item?.platformOnly) return isPlatform;
    if (key.startsWith("mine-")) return hasTenant && canManageMining;
    return hasTenant && (!item?.adminOnly || isAdmin);
  };
  // Set the gate DURING RENDER (not in an effect): child view effects fire
  // before parent effects, so an effect-based flip happened only AFTER the
  // dashboard's first fetch — briefly sending it without X-Tenant-Id and
  // flashing the default tenant's data right after a tenant switch/reload.
  // While auth is still unknown we render the full-screen gate and no view
  // is mounted, so setting it here is both timely and safe.
  setTenantHeaderAllowed(!!auth?.authenticated);

  // Switching tenants remounts the whole app: every view caches per-tenant
  // state fetched before the switch, so a reload is the only sound reset.
  function switchTenant(tenantId: string) {
    if (tenantId === activeTenantId) return;
    setActiveTenantId(tenantId);
    const url = new URL(window.location.href);
    for (const key of ["candidate", "candidate_scope", "replay_run", "session_ref", "skill_ref", "skill_version", "skill_connection", "dataset", "replay"]) {
      url.searchParams.delete(key);
    }
    window.location.assign(url.toString());
  }

  async function refreshLoginInfo() {
    setUserMenuOpen(false);
    setRefreshingLogin(true);
    const status = await refreshAuth();
    setRefreshingLogin(false);
    if (status?.authenticated) {
      toastOk(
        "登录信息已刷新",
        status.user?.display_name || status.user?.id || ""
      );
    }
  }

  async function logout() {
    setUserMenuOpen(false);
    setLoggingOut(true);
    toastOk("正在退出登录…");
    try {
      await api("/api/auth/logout", { method: "POST" });
      setAuth((previous) => ({ ...previous, authenticated: false, needs_setup: false, user: null }));
      toastOk("已退出登录");
    } catch (e: any) {
      // Even if the logout request times out, clear the local session so
      // the user is not stuck on a wedged button.
      setAuth((previous) => ({ ...previous, authenticated: false, needs_setup: false, user: null }));
      const isTimeout = e?.status === undefined && /超时|Timeout|Abort/i.test(e?.message || "");
      toastErr(isTimeout ? "退出超时，已本地清除登录态" : "退出失败", e.message);
    } finally {
      setLoggingOut(false);
    }
  }

  if (!auth) {
    return (
      <div className="grid min-h-screen place-items-center bg-background text-sm text-muted-foreground">
        <div className="flex flex-col items-center gap-4" role="status">
          {checkingAuth ? "正在检查登录状态…" : (
            <>
              <p>暂时无法确认登录状态，正在自动重试…</p>
              <Button variant="outline" onClick={() => void refreshAuth(true)}>重试</Button>
            </>
          )}
        </div>
        <Toaster position="bottom-right" />
      </div>
    );
  }

  if (!auth?.authenticated) {
    return (
      <>
        <LoginGate
          needsSetup={!!auth?.needs_setup}
          registrationEnabled={auth.self_registration_enabled === true}
          onAuthed={() => { setAuth(null); void refreshAuth(); }}
        />
        <Toaster position="bottom-right" />
      </>
    );
  }

  const navSection = navSections.find(({ items }) => items.some(item => item.key === view));
  const navItem = navSection?.items.find(item => item.key === view);
  const CurrentIcon = navItem?.icon;
  return (
    <div className="app-shell flex overflow-hidden" data-sidebar-collapsed={sidebarCollapsed}>
      <aside className="app-sidebar flex shrink-0 flex-col" id="console-sidebar">
        <div className="sidebar-brand flex h-[60px] items-center gap-2.5 border-b border-sidebar-border px-[18px]">
          <div
            className="sidebar-brand-mark grid size-[31px] shrink-0 place-items-center rounded-[10px] bg-primary text-primary-foreground"
            aria-label="TeamEvolver"
            title="TeamEvolver"
          >
            <Layers aria-hidden="true" size={18} />
          </div>
          <div className="sidebar-brand-copy">
            <div className="text-[14px] font-[800] leading-tight">TeamEvolver</div>
            <div className="mt-0.5 text-[9.5px] font-[600] text-muted-soft">团队能力进化平台</div>
          </div>
          <Button variant="ghost" size="icon-sm" className="sidebar-toggle ml-auto shrink-0"
            aria-label={sidebarCollapsed ? "展开侧栏" : "折叠侧栏"} aria-expanded={!sidebarCollapsed}
            aria-controls="console-sidebar" onClick={() => setSidebarCollapsed(value => !value)}>
            <PanelLeft aria-hidden="true" className="size-4" />
          </Button>
        </div>
        {tenants.length > 0 && (
          <TenantSwitcher
            tenants={tenants}
            activeTenantId={activeTenantId}
            onSelect={switchTenant}
          />
        )}
        <ConsoleSidebarNavigation view={view} canView={canView}
          openVikingMissing={openVikingConfigChecked && !openVikingConfigured}
          onSelect={key => { if (key !== "skills" || view !== "skills") navigate(key); setUserMenuOpen(false); }} />
        <UserMenu
          user={auth.user}
          open={userMenuOpen}
          onToggle={() => setUserMenuOpen((v) => !v)}
          refreshing={refreshingLogin}
          loggingOut={loggingOut}
          onRefresh={refreshLoginInfo}
          onLogout={logout}
        />
      </aside>

      {/* ---- Content ---- */}
      <main ref={mainRef} className="app-main min-w-0 flex-1 overflow-auto">
        <header className="console-topbar">
          <div className="console-breadcrumb">
            <div className="flex min-w-0 flex-1 items-center gap-1.5" aria-label="当前位置">
              {view !== "home" && navSection && <>
                <span className="hidden truncate sm:inline">{navSection.label}</span>
                <ChevronRight aria-hidden="true" size={12} className="hidden shrink-0 sm:block" />
              </>}
              {CurrentIcon && <CurrentIcon aria-hidden="true" size={14} className="shrink-0" />}
              <strong className="truncate">{navItem?.label}</strong>
            </div>
            <ConsoleSearch navigate={(next, focus) => {
              navigate(next, next === "skills" && view === "skills" ? { ...focus, skillSelection } : focus);
              setUserMenuOpen(false);
            }}
              canView={canView}
              canViewTab={tab => canViewSettingsTab(tab, { isAdmin, isPlatform, hasTenant })}
              openVikingMissing={openVikingConfigChecked && !openVikingConfigured} />
          </div>
        </header>
        {!canView(view) && <div className="m-6 rounded-xl border p-6">
          <p className="font-semibold">{hasTenant ? "当前身份无权管理此页面" : "尚未进入可访问的租户"}</p>
          <p className="mt-2 text-sm text-muted-foreground">{hasTenant ? "请从左侧选择可用页面。" : "请从左侧选择所属租户；若没有可选租户，请联系租户管理员添加成员关系。你的账号 ID：" + auth.user?.id}</p>
          <Button className="mt-4" variant="outline" onClick={() => void refreshAuth()}>刷新权限</Button>
        </div>}
        {MINE_PAGES.map(({ key, page }) => canView(key) && (
          <div key={`${key}:${activeTenantId}:${auth.user?.id}`} className={cn(view !== key && "hidden")}>
            {openVikingConfigChecked && !openVikingConfigured && view === key ? (
              <OpenVikingRequiredNotice onConfigure={() => navigate("health")} />
            ) : openVikingConfigured ? (
              <MiningView
                active={view === key}
                page={page}
                user={auth.user}
                preferredInputDir={mineInputDir}
                onInputDirChange={setMineInputDir}
                onNavigate={(destination) => {
                  if (destination === "candidates") {
                    navigate("candidates");
                    return;
                  }
                  if (destination === "skills") {
                    navigate("skills", { skillTab: "experiment" });
                    return;
                  }
                  navigate(`mine-${destination}` as MiningViewKey);
                }}
              />
            ) : null}
          </div>
        ))}
        {canView(view) && view === "home" && <ConsoleHome key={activeTenantId} canManage={isAdmin} navigate={navigate} />}
        {canView(view) && view === "evolution-calendar" && <>
          <div className="console-page-shortcut"><Button size="sm" variant="outline" onClick={() => navigate("home")}>返回工作台</Button></div>
          <EvolutionCalendarView key={activeTenantId} onOpen={openCalendarEvent} />
        </>}
        {canView(view) && view === "daily-evolution-report" &&
          <div className="console-page-shortcut"><Button size="sm" variant="outline" onClick={() => navigate("home")}>返回工作台</Button></div>}
        {canView(view) && view === "dashboard" && <>
          <PageHeader title="会话" description="查看实际会话、分析结果与进化来源。" />
          <DashboardView key={activeTenantId} active canManage={isAdmin}
            mode="sessions" onNavigate={next => navigate(next as ViewKey)} />
        </>}
        {canView(view) && view === "skills" && <SkillsView key={`${activeTenantId}:${auth.user?.id}`}
          tab={skillTab ?? "versions"} selection={skillSelection} user={auth.user} navigate={navigate} />}
        {canView(view) && (view === "candidates" || view === "publications") &&
          <CandidateReviewView key={`${activeTenantId}:${view}:${candidateId ?? ""}:${candidateScope ?? ""}`}
            initialCandidateId={candidateId} initialScope={view === "publications" ? "published" : candidateScope ?? "open"}
            active canManage={isAdmin}
            onSelectCandidate={(candidate, scope) => navigate(view, { candidate, candidateScope: scope === "processed" ? scope : undefined })}
            onOpenHistory={() => navigate("replay-history")} />}
        {canView(view) && view === "replay-history" && <>
          <div className="console-page-shortcut"><Button size="sm" variant="outline" onClick={() => navigate("candidates")}>返回候选</Button></div>
          <CandidateReplayHistory key={`${activeTenantId}:${replayRun ?? ""}`} initialRunId={replayRun} active />
        </>}
        {canView(view) && view === "evolution-audit" && <AuditView key={activeTenantId} active
          onOpenTaskLogs={canView("task-logs") ? id => navigate("task-logs", { taskLogId: id }) : undefined} />}
        {canView(view) && view === "task-logs" && <>
          <PageHeader title="日志查询" description="查询当前租户的任务执行、重试和模型校验记录。" badge="运行与审计" scope="tenant" />
          <TaskLogsView key={`${activeTenantId}:${taskLogId ?? ""}`} initialTaskId={taskLogId} />
        </>}
        {canView(view) && view === "filter-audit" && <SessionFilterView key={activeTenantId} active />}
        {canView(view) && (view === "session-settings" || view === "evolution-settings" || view === "tenant-settings") && <>
          <PageHeader title={navItem?.label || "设置"} description={
            view === "session-settings" ? "选择会话来源，在本页完成连接和入库核对。" :
              view === "evolution-settings" ? "管理当前租户的进化策略、链路、模型和回放。" :
                "管理当前租户的成员和执行容量。平台管理员还可管理平台账号与租户。"
          } />
          <SettingsWorkspace key={`${view}:${activeTenantId}:${auth.user?.id}`} workspace={
            view === "session-settings" ? "session" : view === "evolution-settings" ? "evolution" : "tenant"
          } tab={settingsTab} onTab={tab => navigate(view, { settingsTab: tab })}
            user={auth.user} tenantId={hasTenant ? activeTenantId : ""} openVikingConfigured={openVikingConfigured} />
        </>}
        {STANDALONE_PAGES.filter(({ key }) => canView(key) && view === key).map(({ key, title, description, badge, scope, render }) => {
          const active = view === key;
          return (
            <div key={`${key}:${activeTenantId}:${auth.user?.id}:${isAdmin}:${isPlatform}`} className={cn(!active && "hidden")}>
              <PageHeader title={title} description={description} badge={badge} scope={scope} />
              {render({
                active,
                user: auth.user,
                openVikingConfigured,
                openVikingConfigChecked,
                onSharingConfigChange: applySharingConfig,
                onNavigate: navigate,
                activeTenantId,
              })}
            </div>
          );
        })}
      </main>

      <Toaster position="bottom-right" />
    </div>
  );
}

function OpenVikingRequiredNotice({ onConfigure }: { onConfigure: () => void }) {
  return (
    <div className="mx-auto max-w-[760px] px-[22px] py-10">
      <div className="rounded-[14px] border border-amber-300 bg-amber-50 p-5">
        <div className="text-[15px] font-bold text-amber-900">该功能需要先连接 OpenViking</div>
        <p className="mt-2 text-[13px] leading-relaxed text-amber-800">
          Agent 工作空间与平台资产读取 OpenViking 中的团队 Skills、Memory 和资源。
          当前尚未配置 OpenViking 服务凭据，或连接暂不可用。
        </p>
        <ol className="mt-3 list-decimal space-y-1 pl-5 text-[12.5px] leading-relaxed text-amber-800">
          <li>前往「设置 → 运行状态」的 OpenViking 部署区域；</li>
          <li>选择部署方式（火山云 / 自建）并填写 Endpoint、Service Key；</li>
          <li>保存后返回本页，即可浏览与编辑资产。</li>
        </ol>
        <Button className="mt-4" size="sm" onClick={onConfigure}>
          前往运行状态配置
        </Button>
      </div>
    </div>
  );
}

export function TenantSwitcher({
  tenants,
  activeTenantId,
  onSelect,
  projectMode = false,
}: {
  tenants: TenantsResp["tenants"];
  activeTenantId: string;
  onSelect: (tenantId: string) => void;
  projectMode?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const entries = tenants.filter(t => t.status === "active");
  const activeTenant =
    entries.find((t) => t.tenant_id === activeTenantId) ||
    { tenant_id: "", display_name: "请选择租户", status: "active" };
  return (
    <div className={cn("relative", projectMode ? "w-full" : "border-b border-sidebar-border p-2.5")}>
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`${projectMode ? "项目" : "租户"}切换：当前 ${activeTenant.display_name}`}
        onClick={() => setOpen((v) => !v)}
        className={cn(
          "flex w-full items-center gap-2.5 rounded-[12px] border px-2.5 py-2 text-left transition-colors",
          !projectMode && "sidebar-tenant-button",
          open ? "border-accent/30 bg-accent-soft" : "border-transparent hover:border-border hover:bg-muted"
        )}
      >
        <span className="grid size-8 shrink-0 place-items-center rounded-[10px] bg-accent-soft text-accent">
          <Building2 className="size-4" />
        </span>
        <span className={cn("min-w-0 flex-1", !projectMode && "sidebar-tenant-copy")}>
          <span className="block text-[10px] font-[600] uppercase tracking-wide text-muted-soft">{projectMode ? "当前项目" : "当前租户"}</span>
          <span className="block truncate text-[13px] font-semibold">
            {activeTenant.display_name || activeTenant.tenant_id}
          </span>
        </span>
        <ChevronsUpDown className={cn("size-3.5 shrink-0 text-muted-soft", !projectMode && "sidebar-tenant-chevron")} />
      </button>
      {open && (
        <div
          role="menu"
          className="sidebar-tenant-popover absolute left-0 right-0 top-[calc(100%+8px)] z-50 max-h-80 overflow-y-auto rounded-md border border-border bg-surface shadow-[var(--shadow-float)]"
        >
          <div className="p-2"><Input aria-label="搜索项目" placeholder="搜索项目" value={search} onChange={e => setSearch(e.target.value)} /></div>
          {!entries.some(t => t.status === "active" && `${t.display_name} ${t.tenant_id}`.toLowerCase().includes(search.trim().toLowerCase())) && <div role="status" className="p-3 text-xs text-muted-foreground">无匹配项目</div>}
          {entries.filter(t => t.status === "active" && `${t.display_name} ${t.tenant_id}`.toLowerCase().includes(search.trim().toLowerCase())).map((t) => (
            <button
              key={t.tenant_id}
              type="button"
              role="menuitem"
              onClick={() => {
                setOpen(false);
                onSelect(t.tenant_id);
              }}
              className={cn(
                "flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left text-sm hover:bg-muted",
                t.tenant_id === activeTenant.tenant_id && "bg-accent-soft font-semibold"
              )}
            >
              <span className="min-w-0 flex-1 truncate">
                {t.display_name || t.tenant_id}
                <span className="ml-1.5 text-[11px] text-muted-foreground">{t.tenant_id}</span>
              </span>
              {t.status !== "active" && <span className="text-[10px] text-muted-soft">已禁用</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function UserMenu({
  user,
  open,
  refreshing,
  loggingOut,
  onToggle,
  onRefresh,
  onLogout,
}: {
  user?: UserProfile | null;
  open: boolean;
  refreshing: boolean;
  loggingOut: boolean;
  onToggle: () => void;
  onRefresh: () => void;
  onLogout: () => void;
}) {
  const name = user?.display_name || user?.id || "unknown";
  const initials = name.slice(0, 1).toUpperCase();
  return (
    <div className="sidebar-user-footer relative border-t border-sidebar-border p-2.5">
      <div className="sidebar-version px-2 pb-2 text-[10px] font-[600] text-muted-soft">统一控制台 · v1</div>
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`账户菜单：${name}`}
        onClick={onToggle}
        className={cn(
          "sidebar-user-button flex w-full items-center gap-2.5 rounded-[12px] border px-2.5 py-2 text-left transition-colors",
          open ? "border-accent/30 bg-accent-soft" : "border-transparent hover:border-border hover:bg-muted"
        )}
      >
        <span className="grid size-8 shrink-0 place-items-center rounded-[10px] bg-accent text-xs font-bold text-white shadow-sm">
          {initials}
        </span>
        <span className="sidebar-user-copy min-w-0 flex-1">
          <span className="block truncate text-[13px] font-semibold">{name}</span>
          <span className="block text-[10.5px] text-muted-foreground">{user?.platform_role === "platform_admin" ? "平台超级管理员" : user?.tenant_role === "tenant_admin" ? "租户管理员" : "普通成员"}</span>
        </span>
        <ChevronsUpDown className="sidebar-user-chevron size-3.5 shrink-0 text-muted-soft" />
      </button>
      {open && (
        <div role="menu" className="sidebar-user-popover absolute bottom-[calc(100%+8px)] left-2.5 right-2.5 z-50 overflow-hidden rounded-[14px] border border-border bg-surface shadow-[var(--shadow-float)]">
          <div className="border-b border-line px-4 py-3">
            <div className="text-sm font-bold">{name}</div>
            <div className="mt-1 text-xs text-muted-foreground">{user?.email || user?.id || ""}</div>
          </div>
          <button
            type="button"
            role="menuitem"
            disabled={refreshing || loggingOut}
            onClick={onRefresh}
            className="flex w-full items-center gap-2 px-4 py-2.5 text-left text-sm hover:bg-muted disabled:opacity-50"
          >
            <RefreshCw className={refreshing ? "size-4 animate-spin" : "size-4"} />
            {refreshing ? "刷新中…" : "刷新登录信息"}
          </button>
          <button
            type="button"
            role="menuitem"
            disabled={refreshing || loggingOut}
            onClick={onLogout}
            className="flex w-full items-center gap-2 px-4 py-2.5 text-left text-sm text-destructive hover:bg-muted disabled:opacity-50"
          >
            <LogOut className="size-4" />
            {loggingOut ? "退出中…" : "退出登录"}
          </button>
        </div>
      )}
    </div>
  );
}
