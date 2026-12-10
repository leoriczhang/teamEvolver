import { ChevronDown, Settings } from "lucide-react";
import { useEffect, useState } from "react";

import { navSections, type ViewKey } from "@/consoleNavigation";
import { cn } from "@/lib/utils";

type Section = (typeof navSections)[number];

export default function ConsoleSidebarNavigation({ view, onSelect, canView, openVikingMissing }: {
  view: ViewKey;
  onSelect: (view: ViewKey) => void;
  canView: (view: ViewKey) => boolean;
  openVikingMissing: boolean;
}) {
  const inSettings = navSections.some(group => group.settings && group.items.some(item => item.key === view));
  const [settingsOpen, setSettingsOpen] = useState(inSettings);
  const activeGroup = navSections.find(group => group.collapsible && group.items.some(item => item.key === view))?.id;
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>(() => activeGroup ? { [activeGroup]: true } : {});
  useEffect(() => { if (inSettings) setSettingsOpen(true); }, [view, inSettings]);
  useEffect(() => { if (activeGroup) setOpenGroups(open => ({ ...open, [activeGroup]: true })); }, [activeGroup]);

  const visible = ({ items }: Section) => items.filter(item => !item.shortcut && canView(item.key));
  const settings = navSections.filter(group => group.settings && visible(group).length);
  function section(group: Section) {
    const items = visible(group);
    if (!items.length) return null;
    const GroupIcon = items[0].icon;
    return <section key={group.id} className="sidebar-nav-section mb-1.5" aria-label={group.label}>
      {group.collapsible ? <button type="button" className="sidebar-nav-item flex w-full items-center gap-2.5 rounded-full px-3 py-2 text-[13px] font-semibold text-sidebar-foreground hover:bg-sidebar-accent"
        title={group.label} aria-label={group.label} aria-expanded={!!openGroups[group.id]} aria-controls={`nav-${group.id}`}
        onClick={() => setOpenGroups(open => ({ ...open, [group.id]: !open[group.id] }))}>
        <GroupIcon aria-hidden="true" className="size-4 shrink-0" />
        <span className="sidebar-item-label">{group.label}</span>
        <ChevronDown aria-hidden="true" className={cn("sidebar-item-label ml-auto size-3.5", openGroups[group.id] && "rotate-180")} />
      </button> : group.id !== "home" && !group.settings && <div aria-hidden="true" className="sidebar-group-label px-3 pb-1 pt-2.5 text-[10px] font-bold">
        {group.label}
      </div>}
      <div id={`nav-${group.id}`} hidden={group.collapsible && !openGroups[group.id]}>{items.map(({ key, label, icon: Icon, requiresOpenViking }) => {
        const missing = requiresOpenViking && openVikingMissing;
        return <button key={key} type="button" aria-current={view === key ? "page" : undefined}
          aria-label={missing ? `${label}（未配置 OpenViking）` : label}
          title={missing ? `${label}：需先在运行状态中配置 OpenViking` : label}
          onClick={() => onSelect(key)}
          className={cn("sidebar-nav-item flex w-full items-center gap-2.5 rounded-full px-3 py-2 text-[13px] font-semibold",
            view === key ? "bg-sidebar-primary text-sidebar-primary-foreground"
              : "text-sidebar-foreground hover:bg-sidebar-accent hover:text-foreground")}>
          <Icon className="size-4 shrink-0 opacity-85" aria-hidden="true" />
          <span className="sidebar-item-label">{label}</span>
          {missing && <span aria-hidden="true" className="sidebar-item-label ml-auto rounded-full bg-amber-400/25 px-1.5 py-0.5 text-[9.5px] font-bold text-amber-700">未配置</span>}
        </button>;
      })}</div>
    </section>;
  }

  return <nav className="sidebar-nav flex min-h-0 flex-1 flex-col px-2.5 py-3" aria-label="主导航">
    <div className="sidebar-primary-nav min-h-0 flex-1 overflow-y-auto">
      {navSections.filter(group => !group.settings).map(section)}
    </div>
    {!!settings.length && <div className="sidebar-settings">
      <button type="button" className={cn("sidebar-nav-item flex w-full items-center gap-2.5 rounded-full px-3 py-2 text-[13px] font-semibold",
        inSettings ? "text-foreground" : "text-sidebar-foreground hover:bg-sidebar-accent")}
        aria-label="设置" title="设置" aria-controls="console-settings" aria-expanded={settingsOpen}
        onClick={() => setSettingsOpen(open => !open)}>
        <Settings className="size-4 shrink-0 opacity-85" aria-hidden="true" />
        <span className="sidebar-item-label">设置</span>
        <ChevronDown className={cn("sidebar-item-label ml-auto size-3.5", settingsOpen && "rotate-180")} aria-hidden="true" />
      </button>
      <div id="console-settings" className="sidebar-settings-list" hidden={!settingsOpen}>
        {settings.map(section)}
      </div>
    </div>}
  </nav>;
}
