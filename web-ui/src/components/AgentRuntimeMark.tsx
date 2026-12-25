import { Bot } from "lucide-react";
import chatgptLogo from "@/assets/runtime-logos/chatgpt.svg";
import claudeCodeLogo from "@/assets/runtime-logos/claude-code.svg";
import cursorLogo from "@/assets/runtime-logos/cursor.svg";
import deepseekLogo from "@/assets/runtime-logos/deepseek.svg";
import doubaoWorkLogo from "@/assets/runtime-logos/doubao-work.png";
import hermesLogo from "@/assets/runtime-logos/hermes-agent.png";
import kimiCodeLogo from "@/assets/runtime-logos/kimi-code.png";
import opencodeLogo from "@/assets/runtime-logos/opencode.svg";
import piLogo from "@/assets/runtime-logos/pi-agent.svg";
import qoderLogo from "@/assets/runtime-logos/qoder.svg";
import qwenworkLogo from "@/assets/runtime-logos/qwenwork.svg";
import traeLogo from "@/assets/runtime-logos/trae.svg";
import workbuddyLogo from "@/assets/runtime-logos/workbuddy.svg";
import zcodeLogo from "@/assets/runtime-logos/zcode.png";

type RuntimeMark = { label: string; logo?: string; tile?: string };
const teConnectRuntimes: readonly (readonly [string, RuntimeMark])[] = [
  ["codex", { label: "Codex", logo: chatgptLogo, tile: "bg-[#121317] ring-white/10" }],
  ["claude-code", { label: "Claude Code", logo: claudeCodeLogo, tile: "bg-[#fbf1ec] ring-[#eed6ca]" }],
  ["deepseek-harness", { label: "DeepSeek Harness", logo: deepseekLogo, tile: "bg-[#eef2ff] ring-[#d9e2ff]" }],
  ["trae", { label: "Trae", logo: traeLogo, tile: "bg-[#0f1412] ring-white/10" }],
  ["workbuddy", { label: "WorkBuddy", logo: workbuddyLogo }],
  ["doubao-work", { label: "豆包工作", logo: doubaoWorkLogo }],
  ["opencode", { label: "OpenCode", logo: opencodeLogo, tile: "bg-white ring-border" }],
  ["cursor", { label: "Cursor", logo: cursorLogo, tile: "bg-white ring-border" }],
  ["qwenwork", { label: "千问办公", logo: qwenworkLogo, tile: "bg-white ring-border" }],
  ["qoder", { label: "Qoder", logo: qoderLogo, tile: "bg-white ring-border" }],
  ["hermes-agent", { label: "Hermes Agent", logo: hermesLogo, tile: "bg-white ring-border" }],
  ["pi-agent", { label: "Pi Agent", logo: piLogo, tile: "bg-white ring-border" }],
  ["zcode", { label: "ZCode", logo: zcodeLogo }],
  ["kimi-code", { label: "Kimi Code", logo: kimiCodeLogo, tile: "bg-white ring-border" }],
];

export const teConnectRuntimeIds = teConnectRuntimes.map(([id]) => id);
const runtimes = new Map<string, RuntimeMark>([
  ...teConnectRuntimes,
  ["managed-agents", { label: "方舟 MA" }],
]);

export function agentRuntimeLabel(runtime: string) {
  return runtimes.get(runtime)?.label ?? (runtime || "智能体");
}

export function AgentRuntimeMark({ runtime, compact = false, size }: { runtime: string; compact?: boolean; size?: "xs" }) {
  const { logo, tile = "bg-muted ring-border" } = runtimes.get(runtime) ?? {};
  const dimensions = size === "xs"
    ? { tile: "size-3.5 rounded-sm", logo: "size-3", icon: 12 }
    : compact
      ? { tile: "size-5 rounded-md", logo: "size-3.5", icon: 13 }
      : { tile: "size-10 rounded-xl shadow-sm", logo: "size-6", icon: 20 };
  return <span aria-hidden="true"
    className={`grid shrink-0 place-items-center ring-1 ring-inset ${tile} ${dimensions.tile}`}>
    {logo ? <img src={logo} alt="" className={`${dimensions.logo} object-contain`} />
      : <Bot size={dimensions.icon} className="text-muted-foreground" />}
  </span>;
}
