import {
  Activity, BookOpenText, CalendarDays, ClipboardCheck, Database, DownloadCloud,
  FileDiff, FileText, Filter, FolderTree, HardDrive, History, LayoutDashboard, ListChecks, MessageSquare,
  SlidersHorizontal, Users, type LucideIcon,
} from "lucide-react";
import { useEffect, useState } from "react";

type NavItem = {
  key: string;
  label: string;
  icon: LucideIcon;
  adminOnly?: boolean;
  platformOnly?: boolean;
  requiresOpenViking?: boolean;
};

export const NAV_SECTIONS = [
  { id: "home", label: "工作台", items: [
    { key: "home", label: "工作台", icon: LayoutDashboard },
    { key: "my-agents", label: "我的 Agent", icon: DownloadCloud },
    { key: "evolution-calendar", label: "进化日历", icon: CalendarDays, shortcut: true },
    { key: "daily-evolution-report", label: "进化日报", icon: CalendarDays, adminOnly: true, shortcut: true },
  ] },
  { id: "evolution", label: "进化", items: [
    { key: "dashboard", label: "会话", icon: MessageSquare },
    { key: "candidates", label: "候选", icon: ClipboardCheck },
    { key: "system-prompt-evolution", label: "System Prompt", icon: FileDiff, adminOnly: true },
    { key: "publications", label: "发布历史", icon: History },
    { key: "replay-history", label: "候选回放记录", icon: History, shortcut: true },
  ] },
  { id: "knowledge", label: "Agent 上下文", items: [
    { key: "skills", label: "Skills", icon: FileDiff },
    { key: "experience-library", label: "经验库", icon: ClipboardCheck },
    { key: "memory-library", label: "记忆库", icon: BookOpenText },
    { key: "resource-library", label: "资源库", icon: FolderTree },
  ] },
  { id: "experiments", label: "验证", items: [
    { key: "datasets", label: "数据集", icon: Database },
  ] },
  { id: "settings", label: "设置", settings: true, items: [
    { key: "session-settings", label: "接入中心", icon: DownloadCloud, adminOnly: true },
    { key: "evolution-settings", label: "进化设置", icon: SlidersHorizontal, adminOnly: true },
    { key: "tenant-settings", label: "租户与用户", icon: Users, adminOnly: true },
  ] },
  { id: "operations", label: "运行与审计", collapsible: true, items: [
    { key: "health", label: "运行状态", icon: Activity, adminOnly: true },
    { key: "task-logs", label: "日志查询", icon: FileText, adminOnly: true },
    { key: "evolution-audit", label: "进化审计", icon: History },
    { key: "filter-audit", label: "过滤审计", icon: Filter },
    { key: "platform", label: "平台资产", icon: HardDrive, adminOnly: true },
    { key: "identity-audit", label: "权限审计", icon: History, platformOnly: true },
    { key: "observability", label: "链路观测", icon: Activity, platformOnly: true },
  ] },
  { id: "mining", label: "技能挖掘", collapsible: true, items: [
    { key: "mine-overview", label: "挖掘总览", icon: LayoutDashboard, requiresOpenViking: true },
    { key: "mine-sources", label: "知识源", icon: Database, requiresOpenViking: true },
    { key: "mine-jobs", label: "Skill 挖掘", icon: ListChecks, requiresOpenViking: true },
    { key: "mine-knowledge-base", label: "知识库挖掘", icon: BookOpenText, requiresOpenViking: true },
  ] },
] as const satisfies readonly { id: string; label: string; settings?: boolean; collapsible?: boolean; items: readonly (NavItem & { shortcut?: boolean })[] }[];

export type ViewKey = (typeof NAV_SECTIONS)[number]["items"][number]["key"];
export const navSections: readonly {
  id: string; label: string; settings?: boolean; collapsible?: boolean; items: readonly (NavItem & { key: ViewKey; shortcut?: boolean })[];
}[] = NAV_SECTIONS;
const keys = new Set(navSections.flatMap(section => section.items.map(item => item.key)));

export const settingsTabs = {
  "session-settings": ["ma", "sources", "runtime"],
  "evolution-settings": ["policy", "pipeline", "models", "replay"],
  "tenant-settings": ["current", "tenants", "users"],
} as const;
export type SettingsView = keyof typeof settingsTabs;
export type SettingsTab = (typeof settingsTabs)[SettingsView][number];
export const settingsTabLabels: Record<SettingsTab, string> = {
  ma: "MA 自动采集", sources: "数据源拉取", runtime: "Runtime 主动上报",
  policy: "运行策略", pipeline: "进化链路", models: "进化模型", replay: "回放与发布",
  current: "当前租户", tenants: "平台 · 租户", users: "平台 · 用户",
};

export function canViewSettingsTab(tab: SettingsTab, { isAdmin, isPlatform, hasTenant }: {
  isAdmin: boolean; isPlatform: boolean; hasTenant: boolean;
}) {
  if (tab === "tenants" || tab === "users") return isPlatform;
  return isAdmin && hasTenant;
}

const legacySettings: Record<string, { view: SettingsView; settingsTab: SettingsTab }> = {
  "managed-agents": { view: "session-settings", settingsTab: "ma" },
  datasource: { view: "session-settings", settingsTab: "sources" },
  "prompt-studio": { view: "evolution-settings", settingsTab: "pipeline" },
  model: { view: "evolution-settings", settingsTab: "models" },
  members: { view: "tenant-settings", settingsTab: "current" },
  tenants: { view: "tenant-settings", settingsTab: "tenants" },
  users: { view: "tenant-settings", settingsTab: "users" },
};
function validSettingsTab(view: ViewKey, value: string | null | undefined) {
  const tabs = Object.prototype.hasOwnProperty.call(settingsTabs, view)
    ? settingsTabs[view as SettingsView] as readonly SettingsTab[] : [];
  return tabs.find(tab => tab === value);
}

export type SkillTab = "versions" | "experiment";
export type SkillSelection = { name: string; version?: number; connectionId?: string };
type Focus = {
  candidate?: string; replayRun?: string; candidateScope?: "processed"; settingsTab?: SettingsTab; taskLogId?: string;
  skillTab?: SkillTab; skillSelection?: SkillSelection;
};
export type Navigate = (view: ViewKey, focus?: Focus) => void;
type Location = { view: ViewKey } & Focus;

function readLocation(url: URL): Location {
  const params = url.searchParams;
  const raw = params.get("view");
  const legacy = raw && Object.prototype.hasOwnProperty.call(legacySettings, raw) ? legacySettings[raw] : undefined;
  let view: ViewKey = legacy?.view ?? (keys.has(raw as ViewKey) ? raw as ViewKey : "home");
  if (raw === "workspace") view = "skills";
  if (raw === "review-center") view = "candidates";
  if (raw === "agent-assets") view = "memory-library";
  if (raw === "dashboard") {
    if (params.get("tab") === "candidates") view = "candidates";
    if (params.get("tab") === "audit") view = "evolution-audit";
    if (params.get("tab") === "filter") view = "filter-audit";
  }
  const skillName = view === "skills" ? params.get("skill_ref") : null;
  const version = Number(params.get("skill_version"));
  const skillSelection = skillName && skillName === skillName.trim() && skillName !== "." && skillName !== ".."
    && !/[/\\<>?#\p{Cc}]/u.test(skillName) ? {
      name: skillName,
      version: Number.isSafeInteger(version) && version > 0 ? version : undefined,
      connectionId: params.get("skill_connection") ?? undefined,
    } : undefined;
  return {
    view,
    skillTab: view === "skills" && (raw === "workspace" || params.get("skill_tab") === "experiment") ? "experiment" : undefined,
    skillSelection,
    settingsTab: legacy?.settingsTab ?? validSettingsTab(view, params.get("settings_tab")),
    candidate: ["candidates", "publications"].includes(view) ? params.get("candidate") || undefined : undefined,
    replayRun: view === "replay-history" ? params.get("replay_run") || undefined : undefined,
    taskLogId: view === "task-logs" ? params.get("task_log_id") || undefined : undefined,
    candidateScope: view === "candidates" && params.get("candidate_scope") === "processed" ? "processed" : undefined,
  };
}

function writeLocation(url: URL, { view, candidate, replayRun, candidateScope, settingsTab, taskLogId, skillTab, skillSelection }: Location) {
  const params = url.searchParams;
  params.set("view", view);
  params.delete("tab");
  Object.entries({ candidate, replay_run: replayRun, candidate_scope: candidateScope,
    settings_tab: validSettingsTab(view, settingsTab), task_log_id: view === "task-logs" ? taskLogId : undefined,
    skill_tab: view === "skills" && skillTab === "experiment" ? skillTab : undefined,
    skill_ref: view === "skills" ? skillSelection?.name : undefined,
    skill_version: view === "skills" ? skillSelection?.version?.toString() : undefined,
    skill_connection: view === "skills" ? skillSelection?.connectionId : undefined,
  }).forEach(([key, value]) => {
    if (value != null) params.set(key, value);
    else params.delete(key);
  });
  if (view === "skills" && skillTab === "experiment" && skillSelection?.connectionId != null) {
    if (skillSelection.connectionId) params.set("connection_id", skillSelection.connectionId);
    else params.delete("connection_id");
  }
}

export function useConsoleLocation(): [Location, Navigate] {
  const [location, setLocation] = useState(() => readLocation(new URL(window.location.href)));
  useEffect(() => {
    const sync = () => {
      const url = new URL(window.location.href);
      const route = readLocation(url);
      writeLocation(url, route);
      if (url.href !== window.location.href) window.history.replaceState(window.history.state, "", url);
      setLocation(route);
    };
    sync();
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, []);
  const navigate: Navigate = (view, focus) => {
    const next = { view, ...focus };
    const url = new URL(window.location.href);
    if (view !== "dashboard") url.searchParams.delete("session_ref");
    writeLocation(url, next);
    if (url.href !== window.location.href) window.history.pushState(null, "", url);
    setLocation(next);
  };
  return [location, navigate];
}
