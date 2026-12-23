import { ArrowUpRight, Search, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { searchConsole } from "@/consoleSearch";
import { type Navigate, type SettingsTab, type ViewKey } from "@/consoleNavigation";
import { cn } from "@/lib/utils";

export default function ConsoleSearch({ navigate, canView, canViewTab, openVikingMissing }: {
  navigate: Navigate;
  canView: (view: ViewKey) => boolean;
  canViewTab: (tab: SettingsTab) => boolean;
  openVikingMissing: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const trigger = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const selectedRow = useRef<HTMLDivElement>(null);
  const listId = useId();
  const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘ K" : "Ctrl K";
  const results = open ? searchConsole(query, row => canView(row.view) && (!row.tab || canViewTab(row.tab))) : [];
  const selected = Math.min(active, results.length - 1);

  function changeOpen(next: boolean) {
    setOpen(next);
    if (next) {
      setQuery("");
      setActive(0);
    }
  }

  useEffect(() => {
    function handleShortcut(event: globalThis.KeyboardEvent) {
      if (event.defaultPrevented || event.isComposing || event.altKey || event.shiftKey
        || !(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "k") return;
      if (!open && document.querySelector('[data-slot="dialog-content"][data-state="open"]')) return;
      event.preventDefault();
      if (open) input.current?.focus();
      else changeOpen(true);
    }
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, [open]);

  function select(index: number) {
    const row = results[index];
    if (!row) return;
    setOpen(false);
    navigate(row.view, { settingsTab: row.tab, skillTab: row.skillTab });
  }

  function handleKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing || event.keyCode === 229 || !results.length) return;
    if (event.key === "Enter") {
      event.preventDefault();
      select(selected);
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setActive((selected + (event.key === "ArrowDown" ? 1 : -1) + results.length) % results.length);
    }
  }

  useEffect(() => {
    if (open) selectedRow.current?.scrollIntoView?.({ block: "nearest" });
  }, [open, selected]);

  return <>
    <Button ref={trigger} type="button" variant="outline" size="sm" aria-label="全局搜索" aria-haspopup="dialog"
      aria-expanded={open} aria-keyshortcuts="Control+K Meta+K"
      className="h-8 shrink-0 gap-2 px-2.5 sm:min-w-40 sm:justify-start" onClick={() => changeOpen(true)}>
      <Search aria-hidden="true" className="size-4 text-muted-foreground" />
      <span className="hidden text-xs sm:inline">搜索功能</span>
      <kbd className="ml-auto hidden rounded border bg-muted/40 px-1.5 text-[10px] text-muted-foreground sm:inline">{shortcut}</kbd>
    </Button>
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogContent showCloseButton={false}
        className="max-h-[calc(100dvh-2rem)] gap-0 overflow-hidden rounded-2xl border border-border p-0 sm:max-w-[640px]"
        onOpenAutoFocus={event => { event.preventDefault(); input.current?.focus(); }}
        onCloseAutoFocus={event => { event.preventDefault(); trigger.current?.focus(); }}
        onEscapeKeyDown={event => { if (!event.isComposing) setOpen(false); }}>
        <DialogTitle className="sr-only">全局搜索</DialogTitle>
        <DialogDescription className="sr-only">按功能名称或常用叫法查找，按上下方向键选择，回车打开。</DialogDescription>
        <div className="flex items-center gap-2 border-b px-4 py-3">
          <Search className="size-[18px] shrink-0 text-muted-foreground" aria-hidden="true" />
          <Input ref={input} value={query} placeholder="搜索功能，例如：自动进化、接入 MA、任务日志"
            role="combobox" aria-label="搜索功能" aria-autocomplete="list" aria-expanded={true}
            aria-controls={listId} aria-activedescendant={selected >= 0 ? `${listId}-${selected}` : undefined}
            className="min-w-0 border-0 bg-transparent px-1 shadow-none focus-visible:ring-0"
            onChange={event => { setQuery(event.target.value); setActive(0); }} onKeyDown={handleKey} />
          <Button type="button" variant="ghost" size="icon-sm" aria-label="关闭搜索" onClick={() => setOpen(false)}>
            <X className="size-4" aria-hidden="true" />
          </Button>
        </div>
        <div className="overflow-y-auto px-2 py-2 [max-height:min(58dvh,28rem)]">
          <p className="px-3 py-1.5 text-xs font-medium text-muted-foreground">{query.trim() ? "搜索结果" : "功能入口"}</p>
          <div id={listId} role="listbox" aria-label="功能结果">
            {results.map((row, index) => {
              const Icon = row.icon;
              return <div key={row.id} id={`${listId}-${index}`} ref={index === selected ? selectedRow : undefined}
                role="option" aria-selected={index === selected} onMouseDown={event => event.preventDefault()}
                onClick={() => select(index)}
                className={cn("flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 hover:bg-muted",
                  index === selected && "bg-muted")}>
                <span className="grid size-8 shrink-0 place-items-center rounded-lg border bg-background text-muted-foreground">
                  <Icon className="size-4" aria-hidden="true" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px] font-semibold">{row.title}</span>
                  <span className="block truncate text-xs text-muted-foreground">{row.trail}</span>
                </span>
                {row.requiresOpenViking && openVikingMissing && <span className="text-xs text-muted-foreground">未配置</span>}
                <ArrowUpRight className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
              </div>;
            })}
          </div>
          {!results.length && <p className="p-5 text-sm text-muted-foreground">
            {query.trim() ? "没找到相关功能，试试更短的关键词。" : "当前账号没有可访问的功能入口。"}
          </p>}
        </div>
        <div className="flex items-center justify-between gap-2 border-t bg-muted/25 px-4 py-2 text-[11px] text-muted-foreground">
          <span aria-live="polite">{results.length} 个入口</span><span>↑ ↓ 选择　Enter 打开　Esc 关闭</span>
        </div>
      </DialogContent>
    </Dialog>
  </>;
}
