import type { LucideIcon } from "lucide-react";
import { navSections, settingsTabLabels, settingsTabs, type SettingsTab, type SettingsView, type SkillTab, type ViewKey } from "@/consoleNavigation";

type Entry = {
  id: string;
  title: string;
  trail: string;
  view: ViewKey;
  tab?: SettingsTab;
  skillTab?: SkillTab;
  icon: LucideIcon;
  keywords: string;
  requiresOpenViking?: boolean;
};

const pageKeywords: Partial<Record<ViewKey, string>> = {
  home: "首页 任务 看板 概览",
  "my-agents": "我的智能体 个人接入 个人Key 设备 开发Agent 多中台 te-connect",
  "evolution-calendar": "日历 进度 任务排期",
  "daily-evolution-report": "日报 每日汇报 进化简报",
  dashboard: "Session 会话列表 历史会话 对话 入库 上报记录",
  candidates: "候选审核 待发布 进化改动 差异 diff",
  "system-prompt-evolution": "系统提示词 Prompt Agent职责",
  publications: "发布记录 版本发布 谁发布 上线历史",
  "replay-history": "回放记录 回放结果 历史回放 验证结果",
  skills: "Skill 版本 技能版本 Skill历史 云端版本",
  "experience-library": "经验沉淀 经验条目 已发布经验",
  "memory-library": "记忆 Memory",
  "resource-library": "资源 文件 附件",
  datasets: "评测集 测试集 回归用例 候选来源 回放数据集",
  "session-settings": "接入配置 会话来源 接入管理",
  "evolution-settings": "进化配置",
  "tenant-settings": "租户管理 成员 用户管理",
  health: "系统健康 服务状态 Worker OpenViking配置",
  "task-logs": "任务日志 执行日志 日志 报错 错误 重试",
  "evolution-audit": "进化任务记录 Evidence",
  "filter-audit": "会话过滤 过滤原因 过滤规则",
  platform: "系统资产 平台文档",
  "identity-audit": "操作审计 身份审计 访问记录",
  observability: "trace 链路 调用观测",
  "mine-sources": "知识来源 挖掘数据源",
  "mine-jobs": "技能挖掘",
};

const tabKeywords: Record<SettingsTab, string> = {
  ma: "MA接入 接入MA MA配置 ManagedAgent 托管智能体 AgentID 火山方舟自动采集",
  sources: "数据来源 数据源接入 数据源配置 会话拉取",
  runtime: "Runtime接入 主动上报 te-connect 租户Key 接入凭证 Codex Claude TRAE",
  policy: "自动进化 开启自动进化 自进化开关 进化开关 定时调度",
  pipeline: "进化流程 提炼经验 采集分析 进化提示词 阶段配置",
  models: "模型配置 进化模型配置 模型设置 大模型推理 Ark 火山方舟",
  replay: "回放设置 回放配置 自动回放 发布设置 自动发布",
  current: "租户成员 成员管理 容量 并发 当前租户设置",
  tenants: "创建租户 新建租户 租户列表 平台租户管理",
  users: "平台用户管理 创建用户 平台账号 用户列表",
};

const featured = ["dashboard", "candidates", "datasets", "session-settings", "my-agents", "task-logs"];
const entries: Entry[] = navSections.flatMap(({ label, items }) => items.flatMap(item => {
  const page: Entry = {
    id: item.key, title: item.label, trail: label, icon: item.icon, view: item.key,
    keywords: pageKeywords[item.key] ?? "", requiresOpenViking: item.requiresOpenViking,
  };
  if (item.key === "skills") return [page, {
    ...page, id: "skills:experiment", skillTab: "experiment" as const, title: "实验",
    trail: `${label} / ${item.label}`, keywords: "实验工作台 Skill编辑 Skill文件 实验室",
  }];
  const tabs = (settingsTabs[item.key as SettingsView] ?? []) as readonly SettingsTab[];
  return [page, ...tabs.map((tab): Entry => ({
    ...page, id: `${item.key}:${tab}`, tab, title: settingsTabLabels[tab], trail: `${label} / ${item.label}`,
    keywords: tabKeywords[tab],
  }))];
}));

function normalize(text: string) {
  return text.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
}

const indexed = entries.map((entry, order) => ({
  entry, order, title: normalize(entry.title),
  names: [entry.title, entry.view, entry.trail, ...entry.keywords.split(" ")].map(normalize),
}));

export function searchConsole(query: string, allow: (entry: Entry) => boolean): Entry[] {
  const compact = normalize(query);
  const terms = [...new Set(query.trim().split(/\s+/).map(normalize).filter(Boolean))];
  return indexed.filter(row => allow(row.entry)).map(row => {
    if (!compact) {
      const rank = featured.indexOf(row.entry.id);
      return { ...row, score: rank < 0 ? 0 : featured.length - rank };
    }
    const { title, names } = row;
    const score = title === compact ? 5 : title.startsWith(compact) ? 4 : title.includes(compact) ? 3
      : names.includes(compact) ? 2 : (names.some(name => name.includes(compact))
        || terms.every(term => names.some(name => name.includes(term)))) ? 1 : -1;
    return { ...row, score };
  }).filter(row => row.score >= 0).sort((a, b) => b.score - a.score || a.order - b.order).map(row => row.entry);
}
