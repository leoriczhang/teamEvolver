import { Brain, MessageSquareText, Sparkles } from "lucide-react";
import { useEffect,useState } from "react";

import type { UserProfile } from "@/features/admin/api/client";
import TeamMemoryView from "@/features/memory/TeamMemoryView";
import PromptStudioView from "@/features/skills/PromptStudioView";
import { cn } from "@/lib/utils";

type EvolutionTab = "skills" | "prompt" | "memory";

const TABS = [
  { key: "skills" as const, label: "Skills 自进化", icon: Sparkles },
  { key: "prompt" as const, label: "Prompt 自进化", icon: MessageSquareText },
  { key: "memory" as const, label: "团队 Memory 自进化", icon: Brain },
];

export default function EvolutionWorkspaceView({
  active,
  user,
  openVikingConfigured,
}: {
  active: boolean;
  user?: UserProfile | null;
  openVikingConfigured: boolean;
}) {
  const [tab, setTab] = useState<EvolutionTab>("skills");
  const visibleTabs = openVikingConfigured
    ? TABS
    : TABS.filter(({ key }) => key !== "memory");

  useEffect(() => {
    if (!openVikingConfigured && tab === "memory") {
      setTab("skills");
    }
  }, [openVikingConfigured, tab]);

  return (
    <div>
      <div className="section-tabs pt-2.5">
        <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="进化链路">
          {visibleTabs.map(({ key, label, icon: Icon }) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={tab === key}
              onClick={() => setTab(key)}
              className={cn(
                "flex items-center gap-1.5 border-b-2 px-3 py-2 text-[12px] font-[700]",
                tab === key
                  ? "border-accent text-foreground"
                  : "border-transparent text-muted-foreground hover:text-foreground",
              )}
            >
              <Icon className="size-4" />
              {label}
            </button>
          ))}
        </div>
      </div>

      <div hidden={tab !== "skills"}>
        <PromptStudioView active={active && tab === "skills"} user={user} />
      </div>
      <div hidden={tab !== "prompt"}>
        <PromptStudioView mode="prompt" active={active && tab === "prompt"} user={user} />
      </div>
      {openVikingConfigured && (
        <div hidden={tab !== "memory"}>
          <TeamMemoryView active={active && tab === "memory"} user={user} />
        </div>
      )}
    </div>
  );
}
