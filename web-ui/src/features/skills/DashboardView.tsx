import { api,getSkillConnectionId,setSkillConnectionId,tenantHeaders } from "@/api/client";
import {
Empty,
ListViewport,
PaginationControls,
Panel,
Pill,
usePagedItems,
} from "@/components/common";
import { Button } from "@/components/ui/button";
import { clearEntityReference, readEntityReference } from "@/components/EntityReferences";
import type { SkillSelection } from "@/consoleNavigation";
import DatasetSelectionDialog,{ type DatasetSelection } from "@/features/replay/datasets/DatasetSelectionDialog";
import SessionFiltersBar from "@/features/sessions/components/SessionFilters";
import SessionTable from "@/features/sessions/components/SessionTable";
import { useSessionList,type SessionListFilters } from "@/features/sessions/hooks/useSessionList";
import { type SkillListResp } from "@/features/skills/api/client";
import { bindingStatus } from "@/features/skills/bindingStatus";
import { OverviewAnalysis } from "@/features/skills/dashboard/OverviewPanels";
import SessionModal,{ type SessTab } from "@/features/skills/dashboard/SessionModal";
import SkillVersionModal from "@/features/skills/dashboard/SkillVersionModal";
import SkillEditModal from "@/features/skills/skills/SkillEditModal";
import { toastErr,toastOk } from "@/lib/toast";
import { cn } from "@/lib/utils";
import { useCallback,useEffect,useRef,useState,type ReactNode } from "react";

const POLL_MS = 15_000;
const PAGE_SIZE = 20;

function serverPager(page: number, total: number, itemCount: number) {
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const currentPage = Math.min(Math.max(1, page), totalPages);
  const start = (currentPage - 1) * PAGE_SIZE;
  return {
    page: currentPage,
    totalPages,
    visiblePages: Math.min(10, totalPages),
    total,
    start,
    end: start + itemCount,
  };
}

export default function DashboardView({
  active,
  canManage = false,
  mode,
  onNavigate,
  selectedSkill,
  onExperiment,
}: {
  active: boolean;
  canManage?: boolean;
  mode: "sessions" | "skills";
  onNavigate?: (view: string) => void;
  selectedSkill?: SkillSelection;
  onExperiment?: (selection: SkillSelection) => boolean;
}) {
  const [skillList, setSkillList] = useState<SkillListResp | null>(null);
  const [skillError, setSkillError] = useState("");
  const [maConnections, setMaConnections] = useState<{ connection_id: string; config?: { display_name?: string } }[]>([]);
  const [cloudConnection, setCloudConnection] = useState(
    getSkillConnectionId,
  );
  function chooseConnection(value: string) {
    if (value === cloudConnection) return;
    setSkillConnectionId(value);
    setCloudConnection(value);
    setSkillList(null);
    setSkillError("");
  }
  const currentConnection = useRef(cloudConnection);
  currentConnection.current = cloudConnection;
  useEffect(() => {
    const sync = () => {
      if (!active || mode !== "skills") return;
      const selected = getSkillConnectionId();
      if (selected === currentConnection.current) return;
      currentConnection.current = selected;
      setCloudConnection(selected);
      setSkillList(null);
      setSkillError("");
    };
    sync();
    window.addEventListener("console-skill-connection-changed", sync);
    return () => window.removeEventListener("console-skill-connection-changed", sync);
  }, [active, mode]);
  // Session filters start from the URL (shareable/bookmarkable views) and are
  // written back on every change via history.replaceState.
  const FILTER_URL_KEYS = [
    "search",
    "status",
    "decision",
    "case",
    "skill",
    "start",
    "end",
    "sort_by",
    "order",
  ] as const;
  const readFiltersFromUrl = (): SessionListFilters => {
    const p = new URLSearchParams(window.location.search);
    const f: SessionListFilters = {};
    for (const k of FILTER_URL_KEYS) {
      const v = p.get(k);
      if (v) (f as Record<string, string>)[k] = v;
    }
    return f;
  };
  const [sessFilters, setSessFilters] = useState<SessionListFilters>(readFiltersFromUrl);
  const [selectedSessIds, setSelectedSessIds] = useState<string[]>([]);
  const [grouped, setGrouped] = useState(true);
  const [datasetSelection, setDatasetSelection] = useState<{ selection: DatasetSelection; count: number } | null>(null);
  const [exportFormat, setExportFormat] = useState<"csv" | "json">("csv");

  useEffect(() => {
    if (!active || mode !== "sessions") return;
    const p = new URLSearchParams(window.location.search);
    for (const k of FILTER_URL_KEYS) p.delete(k);
    for (const [k, v] of Object.entries(sessFilters)) {
      if (v) p.set(k, String(v));
    }
    const qs = p.toString();
    window.history.replaceState(null, "", qs ? `?${qs}` : window.location.pathname);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessFilters]);

  const sessions = useSessionList({
    grouped,
    filters: sessFilters,
    pageSize: PAGE_SIZE,
    pollMs: POLL_MS,
    enabled: active && mode === "sessions",
  });
  // Skill management modal: editName null=create, string=edit.
  const [skillEditName, setSkillEditName] = useState<string | null | undefined>(undefined);

  const inflight = useRef(false);
  const refreshSequence = useRef(0);
  // modal state
  const [skillModal, setSkillModal] = useState<SkillSelection | null>(null);
  const [sessModal, setSessModal] = useState<{ sid: string; tab: SessTab } | null>(() => {
    const sid = mode === "sessions" && readEntityReference("session");
    return sid ? { sid, tab: "detail" } : null;
  });

  // Batch export via the standalone /conversations/export endpoint.
  // "selected" exports checked sessions; "filtered" reuses the current
  // server-side filters so the export matches exactly what the list shows.
  const handleExport = useCallback(
    async (mode: "selected" | "filtered") => {
      const qs = new URLSearchParams();
      qs.set("format", exportFormat);
      if (mode === "selected") {
        if (!selectedSessIds.length) return;
        qs.set("ids", selectedSessIds.join(","));
      } else {
        for (const [k, v] of Object.entries(sessFilters)) {
          if (v && k !== "sort_by" && k !== "order") qs.set(k, String(v));
        }
      }
      const url = `/api/sessions/export?${qs.toString()}`;
      try {
        const res = await fetch(url, { headers: tenantHeaders(url) });
        if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
        const blob = await res.blob();
        const ext = exportFormat === "csv" ? "csv" : "json";
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `sessions_export.${ext}`;
        a.click();
        URL.revokeObjectURL(a.href);
        const count =
          Number(res.headers.get("X-Export-Count")) ||
          (mode === "selected" ? selectedSessIds.length : sessions.total);
        toastOk(`已导出 ${count} 个会话（${ext.toUpperCase()}）`);
      } catch (e: any) {
        toastErr("导出失败", e?.message || String(e));
      }
    },
    [exportFormat, selectedSessIds, sessFilters, sessions.total]
  );

  const refresh = useCallback(
    async (force: boolean) => {
      if (inflight.current && !force) return;
      const sequence = ++refreshSequence.current;
      inflight.current = true;
      const isCurrent = () => sequence === refreshSequence.current && cloudConnection === currentConnection.current;
      const apply = <T,>(request: Promise<T>, onValue: (value: T) => void, onError?: (error: Error) => void) =>
        request.then(value => {
          if (isCurrent()) onValue(value);
        }, error => {
          if (isCurrent()) onError?.(error);
        });
      await Promise.allSettled([
        apply(api<SkillListResp>("/api/skills", { headers: { "X-MA-Connection-Id": cloudConnection } }), value => {
          setSkillList(value);
          setSkillError("");
        }, error => setSkillError(error?.message || "Skill 列表请求失败")),
        apply(api<{ connections: typeof maConnections }>("/api/ma/connections"),
          value => setMaConnections(value.connections || [])),
      ]);
      if (sequence === refreshSequence.current) inflight.current = false;
    },
    [cloudConnection]
  );

  // poll
  useEffect(() => {
    if (!active || mode !== "skills") return;
    refresh(true);
    const id = setInterval(() => refresh(false), POLL_MS);
    return () => clearInterval(id);
  }, [active, mode, refresh]);

  const skills = Object.fromEntries(
    (skillList?.skills || []).map((skill) => [
      skill.connection_id ? `${skill.connection_id}:${skill.name}` : skill.name,
      skill,
    ])
  );
  const skillNames = Object.keys(skills);
  const skillPager = usePagedItems(skillNames);
  const selectedKey = selectedSkill?.connectionId ? `${selectedSkill.connectionId}:${selectedSkill.name}` : selectedSkill?.name;
  const selectedIndex = selectedKey == null ? -1 : skillNames.indexOf(selectedKey);
  const { setPage: setSkillPage, pageSize: skillPageSize } = skillPager;
  useEffect(() => {
    if (active && selectedIndex >= 0) setSkillPage(Math.floor(selectedIndex / skillPageSize) + 1);
  }, [active, selectedKey, selectedIndex, skillPageSize, setSkillPage]);
  const sessPager = serverPager(sessions.page, sessions.total, sessions.rows?.length || 0);

  return (
    <div className="workspace-page overview-page">
      {mode === "sessions" && <>
      <div className="workspace-tools">
        <Button variant="outline" size="sm" onClick={() => onNavigate?.("filter-audit")}>过滤审计</Button>
        <Button variant="outline" size="sm" onClick={sessions.reload}>刷新</Button>
      </div>
      {datasetSelection && <DatasetSelectionDialog
        selection={datasetSelection.selection} selectionCount={datasetSelection.count}
        onClose={() => setDatasetSelection(null)}
        onSaved={() => { setDatasetSelection(null); onNavigate?.("datasets"); }}
      />}
        <OverviewAnalysis sessions={sessions} />
      <Panel
        title={<label>{grouped ? "会话" : "归档批次"} <select aria-label="会话显示方式"
          className="ml-2 rounded border px-2 py-1 text-sm" value={grouped ? "conversation" : "batch"}
          onChange={e => { setSelectedSessIds([]); setGrouped(e.target.value === "conversation"); }}>
          <option value="conversation">按原会话</option><option value="batch">按归档批次</option>
        </select></label>}
        className="overview-sessions"
        count={
          sessions.rows
            ? `${sessions.total} 条`
            : sessions.loading
              ? "加载中…"
              : sessions.error
                ? ""
                : "0 条"
        }
      >
        <SessionFiltersBar
          value={sessFilters}
          onApply={setSessFilters}
          skillOptions={sessions.skillCounts}
        />
        {!grouped && <details className="overview-batch">
          <summary>批量操作与导出{selectedSessIds.length > 0 && ` · 已选 ${selectedSessIds.length} 条`}</summary>
          <div className="flex flex-wrap items-center gap-2">
              <Button variant="outline" size="sm" disabled={!selectedSessIds.length}
                onClick={() => setDatasetSelection({ selection: { session_ids: [...selectedSessIds] }, count: selectedSessIds.length })}>
                选中存为数据集
              </Button>
              <Button variant="outline" size="sm" disabled={!sessions.total}
                onClick={() => setDatasetSelection({ selection: { filters: { ...sessFilters } }, count: sessions.total })}>
                筛选存为数据集
              </Button>
              <select
                value={exportFormat}
                onChange={(e) => setExportFormat(e.target.value as "csv" | "json")}
                className="h-8 rounded-lg border border-border bg-background px-2 text-xs font-semibold outline-none"
                title="导出文件格式"
              >
                <option value="csv">CSV (Excel)</option>
                <option value="json">JSON</option>
              </select>
              <Button
                variant="outline"
                size="sm"
                disabled={!selectedSessIds.length}
                title={selectedSessIds.length ? "导出勾选的会话" : "先在列表中勾选会话"}
                onClick={() => handleExport("selected")}
              >
                导出选中 ({selectedSessIds.length})
              </Button>
              <Button
                variant="outline"
                size="sm"
                title={`按当前筛选条件批量导出，将导出 ${sessions.total} 条`}
                onClick={() => handleExport("filtered")}
              >
                导出筛选结果 ({sessions.total})
              </Button>
              {selectedSessIds.length > 0 && (
                <Button
                  variant="ghost"
                  size="sm"
                  title="清空勾选"
                  onClick={() => setSelectedSessIds([])}
                >
                  清空勾选
                </Button>
              )}
          </div>
        </details>}
        {sessions.stats && (
          <div className="border-b border-line px-4 py-2 text-xs text-muted-foreground">
            <span>
              平均分{" "}
              <span className="font-mono font-semibold text-foreground">
                {sessions.stats.avg_score != null ? sessions.stats.avg_score.toFixed(2) : "—"}
              </span>
            </span>
          </div>
        )}
        <SessionTable
          compact
          rows={sessions.rows}
          emptyText={
            sessions.loading
              ? "会话加载中…（新租户首次加载可能需要数秒）"
              : sessions.error
                ? "会话列表暂不可用（自动重试中）：" + sessions.error
                : "暂无会话"
          }
          onOpen={(sid, tab) => setSessModal({ sid, tab })}
          selectedIds={selectedSessIds}
          onToggleSelect={!grouped ? (sid, checked) =>
            setSelectedSessIds((prev) =>
              checked ? [...new Set([...prev, sid])] : prev.filter((id) => id !== sid)
            )
          : undefined}
          onSelectAll={!grouped ? (checked) =>
            setSelectedSessIds((prev) => {
              const pageIds = (sessions.rows || [])
                .map((r) => r.session_id)
                .filter(Boolean) as string[];
              if (checked) {
                return [...new Set([...prev, ...pageIds])];
              }
              return prev.filter((id) => !pageIds.includes(id));
            })
          : undefined}
        />
        <PaginationControls {...sessPager} onPageChange={sessions.setPage} />
      </Panel>
      </>}
      {mode === "skills" && <>
      <div className="workspace-tools"><Button variant="outline" size="sm" onClick={() => void refresh(true)}>刷新</Button></div>
      <Panel
        title={
          <div className="flex w-full items-center justify-between">
            <span>
              技能版本{" "}
              <span className="text-xs font-normal text-muted-foreground">
                （点击行查看详情 / 切换版本）
              </span>
            </span>
            <div className="flex items-center gap-2">
              {maConnections.length > 1 && <select aria-label="MA Skill 连接"
                className="h-8 rounded-md border bg-background px-2 text-xs" value={cloudConnection}
                onChange={e => chooseConnection(e.target.value)}>
                <option value="">全部连接</option>
                {maConnections.map(c => <option key={c.connection_id} value={c.connection_id}>
                  {c.config?.display_name || c.connection_id}
                </option>)}
              </select>}
              <Button
                variant="outline"
                size="sm"
                onClick={() => setSkillEditName(null)}
              >
                + 新建技能
              </Button>
            </div>
          </div>
        }
        count={skillList ? `${skillNames.length} 个` : "—"}
      >
        {skillError && <div role="alert" className="flex items-center justify-between gap-3 p-4 text-sm text-destructive">
          <span>Skills 加载失败：{skillError}{skillList ? "；当前显示上次成功加载的数据。" : ""}</span>
          <Button variant="outline" size="sm" onClick={() => void refresh(true)}>重试加载 Skills</Button>
        </div>}
        {!skillList && !skillError ? <Empty>正在加载 Skills…</Empty>
        : !skillNames.length && !skillError ? (
          <Empty>注册表为空</Empty>
        ) : !!skillNames.length && (
          <>
            <ListViewport>
              <Table headers={["技能名", "Skill ID", "版本", "操作"]}>
                {skillPager.items.map((n) => {
                  const s = skills[n];
                  const name = s.name;
                  const select = () => {
                    if (s.connection_id) chooseConnection(s.connection_id);
                  };
                  const v = s.version || 0;
                  const canRoll = v > 1;
                  const target = { name, version: v, connectionId: s.connection_id || "" };
                  const chosen = selectedSkill?.name === name && selectedSkill.connectionId === target.connectionId;
                  return (
                    <tr
                      key={n}
                      className={cn("clickable", chosen && "bg-primary/5")}
                      onClick={() => { select(); setSkillModal(target); }}
                    >
                      <Td>{name}{s.connection_id && <span className="ml-2 text-xs text-muted-foreground">
                        {s.connection_id}
                      </span>}</Td>
                      <Td className="mono">{s.skill_id || "-"}</Td>
                      <Td>
                        <Pill tone="green">v{v}</Pill>
                        {s.connection_id && <span className="ml-2">
                          <Pill tone={bindingStatus(s).tone}>{bindingStatus(s).label}</Pill>
                        </span>}
                      </Td>
                      <td className="border-b border-line px-4 py-2.5 align-top">
                        <div className="flex items-center gap-2">
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={(e) => {
                              e.stopPropagation();
                              select(); setSkillEditName(name);
                            }}
                          >
                            编辑
                          </Button>
                          {canRoll || onExperiment ? (
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={(e) => {
                                e.stopPropagation();
                                select(); setSkillModal(target);
                              }}
                            >
                              {canRoll ? "版本 / 回滚" : "版本详情"}
                            </Button>
                          ) : (
                            <span className="text-xs text-muted-foreground">—</span>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </Table>
            </ListViewport>
            <PaginationControls {...skillPager} onPageChange={skillPager.setPage} />
          </>
        )}
      </Panel>

      {/* modals */}
      <SkillVersionModal
        key={JSON.stringify([skillModal?.connectionId, skillModal?.name])}
        name={skillModal?.name ?? null}
        initialVersion={skillModal?.version ?? null}
        open={active && !!skillModal}
        onClose={() => setSkillModal(null)}
        onRolled={() => refresh(true)}
        onExperiment={onExperiment && skillModal ? version => {
          if (onExperiment({ ...skillModal, version })) setSkillModal(null);
        } : undefined}
      />
      <SkillEditModal
        name={skillEditName}
        open={active && skillEditName !== undefined}
        onClose={() => setSkillEditName(undefined)}
        onSaved={() => refresh(true)}
      />
      </>}
      {mode === "sessions" && <SessionModal
        sid={sessModal?.sid ?? null}
        canDistill={canManage}
        initialTab={sessModal?.tab ?? "detail"}
        open={!!sessModal}
        onClose={() => { clearEntityReference("session"); setSessModal(null); }}
      />}
    </div>
  );
}

function Table({
  headers,
  children,
}: {
  headers: string[];
  children: ReactNode;
}) {
  return (
    <table className="w-full border-collapse">
      <thead>
        <tr>
          {headers.map((h) => (
            <th
              key={h}
              className="border-b border-line px-4 py-2.5 text-left text-xs font-semibold text-muted-foreground"
            >
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>{children}</tbody>
    </table>
  );
}

function Td({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <td className={`border-b border-line px-4 py-2.5 align-top ${className || ""}`}>{children}</td>
  );
}
