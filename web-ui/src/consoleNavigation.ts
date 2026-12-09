import {
  Activity, BookOpenText, Building2, CalendarDays, ClipboardCheck, Database, DownloadCloud,
  FileDiff, Filter, FolderTree, HardDrive, History, LayoutDashboard, ListChecks, MessageSquare,
  SlidersHorizontal, TerminalSquare, Users, type LucideIcon,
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
    { key: "evolution-calendar", label: "进化日历", icon: CalendarDays, shortcut: true },
    { key: "daily-evolution-report", label: "进化日报", icon: CalendarDays, adminOnly: true, shortcut: true },
  ] },
  { id: "evolution", label: "进化", items: [
    { key: "dashboard", label: "会话", icon: MessageSquare },
    { key: "candidates", label: "候选", icon: ClipboardCheck },
    { key: "publications", label: "发布历史", icon: History },
    { key: "replay-history", label: "候选回放记录", icon: History, shortcut: true },
  ] },
  { id: "knowledge", label: "Agent 上下文", items: [
    { key: "skills", label: "Skill 版本", icon: FileDiff },
    { key: "experience-library", label: "经验库", icon: ClipboardCheck },
    { key: "memory-library", label: "记忆库", icon: BookOpenText },
    { key: "resource-library", label: "资源库", icon: FolderTree },
  ] },
  { id: "experiments", label: "实验与数据集", items: [
    { key: "workspace", label: "实验工作台", icon: FolderTree },
    { key: "datasets", label: "数据集", icon: Database },
  ] },
  { id: "connection", label: "租户接入与配置", settings: true, items: [
    { key: "members", label: "成员与接入", icon: Users, adminOnly: true },
    { key: "managed-agents", label: "MA 接入", icon: DownloadCloud, adminOnly: true },
    { key: "datasource", label: "数据源接入", icon: DownloadCloud, adminOnly: true },
    { key: "model", label: "模型配置", icon: SlidersHorizontal, adminOnly: true },
    { key: "prompt-studio", label: "进化规则", icon: TerminalSquare, adminOnly: true },
  ] },
  { id: "operations", label: "运行与审计", settings: true, items: [
    { key: "health", label: "运行状态", icon: Activity, adminOnly: true },
    { key: "evolution-audit", label: "进化审计", icon: History },
    { key: "filter-audit", label: "过滤审计", icon: Filter },
    { key: "platform", label: "平台资产", icon: HardDrive, adminOnly: true },
    { key: "identity-audit", label: "权限审计", icon: History, platformOnly: true },
    { key: "observability", label: "链路观测", icon: Activity, platformOnly: true },
  ] },
  { id: "mining", label: "技能挖掘", settings: true, items: [
    { key: "mine-overview", label: "挖掘总览", icon: LayoutDashboard, requiresOpenViking: true },
    { key: "mine-sources", label: "知识源", icon: Database, requiresOpenViking: true },
    { key: "mine-jobs", label: "Skill 挖掘", icon: ListChecks, requiresOpenViking: true },
    { key: "mine-knowledge-base", label: "知识库挖掘", icon: BookOpenText, requiresOpenViking: true },
  ] },
  { id: "platform", label: "平台管理", settings: true, items: [
    { key: "users", label: "平台用户", icon: Users, platformOnly: true },
    { key: "tenants", label: "租户管理", icon: Building2, platformOnly: true },
  ] },
] as const satisfies readonly { id: string; label: string; settings?: boolean; items: readonly (NavItem & { shortcut?: boolean })[] }[];

export type ViewKey = (typeof NAV_SECTIONS)[number]["items"][number]["key"];
export const navSections: readonly {
  id: string; label: string; settings?: boolean; items: readonly (NavItem & { key: ViewKey; shortcut?: boolean })[];
}[] = NAV_SECTIONS;
const keys = new Set(navSections.flatMap(section => section.items.map(item => item.key)));

type Focus = { candidate?: string; replayRun?: string; candidateScope?: "processed" };
export type Navigate = (view: ViewKey, focus?: Focus) => void;
type Location = { view: ViewKey } & Focus;

function readLocation(url: URL): Location {
  const params = url.searchParams;
  const raw = params.get("view");
  let view: ViewKey = keys.has(raw as ViewKey) ? raw as ViewKey : "home";
  if (raw === "review-center") view = "candidates";
  if (raw === "agent-assets") view = "memory-library";
  if (raw === "dashboard") {
    if (params.get("tab") === "candidates") view = "candidates";
    if (params.get("tab") === "audit") view = "evolution-audit";
    if (params.get("tab") === "filter") view = "filter-audit";
  }
  return {
    view,
    candidate: ["candidates", "publications"].includes(view) ? params.get("candidate") || undefined : undefined,
    replayRun: view === "replay-history" ? params.get("replay_run") || undefined : undefined,
    candidateScope: view === "candidates" && params.get("candidate_scope") === "processed" ? "processed" : undefined,
  };
}

function writeLocation(url: URL, { view, candidate, replayRun, candidateScope }: Location) {
  const params = url.searchParams;
  params.set("view", view);
  params.delete("tab");
  Object.entries({ candidate, replay_run: replayRun, candidate_scope: candidateScope }).forEach(([key, value]) => {
    if (value) params.set(key, value);
    else params.delete(key);
  });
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
    if (view !== "workspace") url.searchParams.delete("skill_ref");
    writeLocation(url, next);
    if (url.href !== window.location.href) window.history.pushState(null, "", url);
    setLocation(next);
  };
  return [location, navigate];
}
