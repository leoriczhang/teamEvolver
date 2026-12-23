import { PageHeader } from "@/components/common";
import type { Navigate, SkillSelection, SkillTab } from "@/consoleNavigation";
import type { UserProfile } from "@/features/admin/api/client";
import DashboardView from "@/features/skills/DashboardView";
import SkillWorkbenchView from "@/features/skills/SkillWorkbenchView";
import { FileDiff, FlaskConical } from "lucide-react";
import { Tabs } from "radix-ui";
import { useCallback, useEffect, useRef, useState } from "react";

const tabStyle = "inline-flex items-center gap-1.5 border-b-2 border-transparent px-3 py-2.5 text-sm font-medium text-muted-foreground hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring data-[state=active]:border-primary data-[state=active]:text-primary";
const selectionKey = (selection?: SkillSelection) => JSON.stringify([selection?.connectionId, selection?.name, selection?.version]);

export default function SkillsView({ tab, selection, user, navigate }: {
  tab: SkillTab;
  selection?: SkillSelection;
  user?: UserProfile | null;
  navigate: Navigate;
}) {
  const experimenting = tab === "experiment";
  const [hasOpenedExperiment, setHasOpenedExperiment] = useState(experimenting);
  const draftDirty = useRef(false);
  const handleDraftChange = useCallback((dirty: boolean) => { draftDirty.current = dirty; }, []);
  useEffect(() => {
    if (experimenting) setHasOpenedExperiment(true);
  }, [experimenting]);

  function startExperiment(target: SkillSelection) {
    if (selectionKey(target) !== selectionKey(selection) && draftDirty.current
        && !window.confirm("当前实验有未保存的改动，切换实验会丢弃这些改动。是否继续？")) return false;
    navigate("skills", { skillTab: "experiment", skillSelection: target });
    return true;
  }

  return <>
    <PageHeader title="Skills" description="查看正式版本和 Agent 挂载状态，或用独立实验验证 Skill 改动。" />
    <Tabs.Root value={tab} activationMode="manual"
      onValueChange={value => navigate("skills", { skillTab: value as SkillTab, skillSelection: selection })}>
      <div className="mx-4 mt-2 flex flex-wrap items-center justify-between gap-x-4 border-b border-border sm:mx-6">
        <Tabs.List aria-label="Skills 视图" className="-mb-px flex gap-2">
          <Tabs.Trigger value="versions" className={tabStyle}><FileDiff aria-hidden="true" size={15} />版本</Tabs.Trigger>
          <Tabs.Trigger value="experiment" className={tabStyle}><FlaskConical aria-hidden="true" size={15} />实验</Tabs.Trigger>
        </Tabs.List>
        {selection && <span className="max-w-full truncate pb-2 text-xs text-muted-foreground sm:py-2">
          <span className="font-medium text-foreground">{selection.name}</span>
          {selection.version && <span className="ml-2">实验基线 v{selection.version}</span>}
        </span>}
      </div>
      <Tabs.Content forceMount value="versions" hidden={experimenting}>
        <DashboardView active={!experimenting} canManage={user?.role === "admin"} mode="skills"
          selectedSkill={selection} onExperiment={startExperiment} />
      </Tabs.Content>
      <Tabs.Content forceMount value="experiment" hidden={!experimenting} className="[--wb-page-offset:222px]">
        {(experimenting || hasOpenedExperiment) && <SkillWorkbenchView key={selectionKey(selection)}
          active={experimenting} user={user} selection={selection} onDraftChange={handleDraftChange} />}
      </Tabs.Content>
    </Tabs.Root>
  </>;
}
