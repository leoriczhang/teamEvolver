import { Brain,Sparkles } from "lucide-react";
import { useEffect,useState } from "react";

import type { UserProfile } from "@/features/admin/api/client";
import TeamMemoryView from "@/features/memory/TeamMemoryView";
import PromptStudioView from "@/features/skills/PromptStudioView";
import { cn } from "@/lib/utils";

type EvolutionTab = "skills" | "memory";

const TABS = [
  { key: "skills" as const, label: "Skills 自进化", icon: Sparkles },
  { key: "memory" as const, label: "团队 Memory 自进化", icon: Brain },
];

export default function EvolutionWorkspaceView({
  active,
  user,
  openVikingConfigured,
  centralizedSettings = false,
}: {
  active: boolean;
  user?: UserProfile | null;
  openVikingConfigured: boolean;
  centralizedSettings?: boolean;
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
        <div className="workspace-switch" role="tablist" aria-label="进化链路类型">
          {visibleTabs.map(({ key, label, icon: Icon }) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={tab === key}
              onClick={() => setTab(key)}
            >
              <Icon className="size-4" />
              {label}
            </button>
          ))}
        </div>
      </div>

      <div className={cn(tab !== "skills" && "hidden")}>
        <PromptStudioView active={active && tab === "skills"} user={user} centralizedSettings={centralizedSettings} />
      </div>
      {openVikingConfigured && (
        <div className={cn(tab !== "memory" && "hidden")}>
          <TeamMemoryView active={active && tab === "memory"} user={user} />
        </div>
      )}
    </div>
  );
}
