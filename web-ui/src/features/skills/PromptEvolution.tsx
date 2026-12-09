import { Empty, Pill } from "@/components/common";
import { MarkdownDocument } from "@/components/MarkdownWorkspace";
import { DiffView } from "@/components/WorkspaceDiffView";
import { Button } from "@/components/ui/button";
import {
  maConnection, maConnections, maPromptWorkspace, publishMAPromptWorkspace, saveConnection, startMAJob,
  type MAConnection, type MAPromptActivity, type MAPromptBaseline, type MAPromptChange, type MAPromptWorkspace,
} from "@/features/ma/api/client";
import { maTime } from "@/features/ma/ReleaseHistory";
import { FileDiff, RefreshCw } from "lucide-react";
import { lazy, Suspense, useEffect, useMemo, useState } from "react";

const CodeEditor = lazy(() => import("@/features/skills/workbench/CodeEditor"));
const ignoreCursor = () => {};

const labels: Record<string, string> = {
  candidate: "待审阅候选", no_change: "无需改动", no_baseline: "未读到当前 System Prompt",
  insufficient_evidence: "含有效 Prompt 快照的独立会话不足",
  normalization_rejected: "规范化未通过等义检查",
  queued: "排队中", running: "生成中", retry_wait: "等待重试", failed: "生成失败", cancelled: "已取消",
};
const pending = new Set(["queued", "running", "retry_wait", "waiting_external", "reconciling"]);
const publishErrors: Record<string, string> = {
  ma_prompt_publish_baseline_changed: "线上 Agent 已换版，请用新基线重新生成候选。",
  ma_prompt_publish_candidate_changed: "当前连接或候选已变化，请重新生成候选。",
  ma_prompt_publish_readback_conflict: "回读发现线上版本不一致，请核对 MA 版本历史。",
};

const origin: Record<string, string> = {
  te_evolution: "TE 生成", manual: "人工修改", te_evolution_and_manual: "TE 生成与人工修改",
};

function publicationLabel(run: MAPromptActivity) {
  if (run.result?.status === "published") return `已发布 v${run.result.published_version}`;
  if (run.result?.status === "conflict") return "发布有冲突";
  const job = run.status;
  if (job === "reconciling" || job === "waiting_external") return "正在核对线上结果";
  if (pending.has(job)) return "发布中";
  if (job === "cancelled") return "发布已取消";
  if (job === "failed") return "发布失败";
  return labels[job] || job;
}

type Draft = { base: MAPromptBaseline; manual: string | null; selected: string[] };

function composeDraft(text: string, edits: MAPromptChange[]) {
  const patches = edits.map(edit => ({
    index: text.indexOf(edit.before), last: text.lastIndexOf(edit.before), edit,
  })).sort((a, b) => b.index - a.index);
  let right = text.length;
  let result = text;
  for (const { index, last, edit } of patches) {
    const end = index + edit.before.length;
    if (index < 0 || index !== last || end > right) return null;
    result = result.slice(0, index) + edit.after + result.slice(end);
    right = index;
  }
  return result;
}

function fitsDiff(before: string, after: string) {
  return (before.split("\n").length + 1) * (after.split("\n").length + 1) < 4_000_000;
}

export default function PromptEvolution({ active }: { active: boolean }) {
  const [connections, setConnections] = useState<MAConnection[]>();
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const load = async () => {
      const items: MAConnection[] = [];
      let after = "";
      do {
        const page = await maConnections(after, controller.signal);
        items.push(...page.connections);
        if (page.next_after && page.next_after === after) throw new Error("无法继续读取连接");
        after = page.next_after || "";
      } while (after && !controller.signal.aborted);
      if (!controller.signal.aborted) {
        setConnections(items);
        setSelected(current => items.some(item => item.connection_id === current) ? current :
          (items.find(item => item.enabled)?.connection_id || items[0]?.connection_id || ""));
      }
    };
    void load().catch(e => { if (!controller.signal.aborted) setError(String(e.message || e)); });
    return () => controller.abort();
  }, [active]);
  if (!active) return null;
  if (error) return <p className="p-5 text-destructive" role="alert">{error}</p>;
  if (!connections) return <p className="p-5 text-muted-foreground" role="status">正在加载 MA 连接…</p>;
  if (!connections.length) return <Empty>当前租户没有 MA 连接。</Empty>;
  const connection = connections.find(item => item.connection_id === selected);
  return <div className="mx-auto max-w-[1320px] space-y-5 p-5">
    <label className="flex flex-wrap items-center gap-3 text-sm font-medium">
      入口 Agent
      <select className="rounded-md border bg-background px-3 py-2" value={selected}
        onChange={e => setSelected(e.target.value)}>
        {connections.map(c => <option key={c.connection_id} value={c.connection_id}>
          {c.config.display_name || c.connection_id}{c.enabled ? "" : "（已暂停）"}
        </option>)}
      </select>
    </label>
    {connection && <PromptCandidates key={selected} connection={connection} onConnectionChange={updated =>
      setConnections(items => items?.map(item => item.connection_id === updated.connection_id ? updated : item))} />}
  </div>;
}

function PromptCandidates({ connection, onConnectionChange }: {
  connection: MAConnection; onConnectionChange: (updated: MAConnection) => void;
}) {
  const connectionId = connection.connection_id;
  const [workspace, setWorkspace] = useState<MAPromptWorkspace>();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [readError, setReadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [busy, setBusy] = useState(false);
  const [submitted, setSubmitted] = useState<{ id: string; kind: "generate" | "publish" }>();
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let flight = false;
    const read = async () => {
      if (flight) return;
      flight = true;
      try {
        const result = await maPromptWorkspace(connectionId, controller.signal);
        if (!controller.signal.aborted) {
          setWorkspace(result);
          setReadError("");
        }
      } catch (e) {
        if (!controller.signal.aborted) setReadError(e instanceof Error ? e.message : "无法读取当前 Prompt");
      } finally {
        flight = false;
      }
    };
    void read();
    const timer = setInterval(read, 15_000);
    return () => { controller.abort(); clearInterval(timer); };
  }, [connectionId, refresh]);
  useEffect(() => {
    if (submitted?.kind !== "publish") return;
    const result = workspace?.publications.find(run => run.job_id === submitted.id)?.result;
    if (result?.status === "published" && result.published_version === workspace?.baseline.version) {
      setDraft(null);
      setSubmitted(undefined);
    }
  }, [submitted, workspace]);

  const changes = useMemo(() => workspace?.groups.flatMap(group => group.edits) || [], [workspace]);
  const base = draft?.base || workspace?.baseline;
  const stale = !!(base && workspace && (base.sha256 !== workspace.baseline.sha256
    || base.version !== workspace.baseline.version || base.id !== workspace.baseline.id));
  const ids = draft?.selected || [];
  const chosen = changes.filter(change => ids.includes(change.id));
  const manual = draft?.manual ?? null;
  const working = manual ?? base?.system ?? "";
  const reviewed = useMemo(() => composeDraft(working, chosen), [working, chosen]);
  const waiting = !!(submitted && !(submitted.kind === "publish"
    ? workspace?.publications.some(run => run.job_id === submitted.id) : workspace?.generation));
  const publishing = !!(waiting && submitted?.kind === "publish"
    || workspace?.publications.some(run => pending.has(run.status)));
  const generation = workspace?.generation;
  const disabled = !connection.enabled || busy || publishing || !!readError || !workspace;
  const generationBusy = !!(generation && pending.has(generation.status)) || (waiting && submitted?.kind === "generate");
  const canPublish = !disabled && !stale && reviewed !== null && !!reviewed.trim()
    && reviewed !== base?.system && chosen.length === ids.length
    && new TextEncoder().encode(reviewed).length <= 128 * 1024;

  function revise(update: (current: Draft) => Draft) {
    if (!base) return;
    setDraft(current => {
      const next = update(current || { base, manual: null, selected: [] });
      return next.manual !== null || next.selected.length ? next : null;
    });
  }

  async function act(kind: "generate" | "publish", request: () => Promise<{ job_id: string }>) {
    setBusy(true);
    setActionError("");
    try {
      const job = await request();
      setSubmitted({ kind, id: job.job_id });
      setRefresh(value => value + 1);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "任务受理失败");
      setRefresh(value => value + 1);
    } finally { setBusy(false); }
  }
  async function toggleAutomatic() {
    setBusy(true);
    setActionError("");
    try {
      const updated = await saveConnection({ expected_revision: connection.revision,
        prompt_evolution_enabled: !connection.config.prompt_evolution_enabled }, connectionId);
      onConnectionChange("job_id" in updated ? await maConnection(connectionId) : updated);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "设置保存失败");
      void maConnection(connectionId).then(onConnectionChange).catch(() => {});
    } finally {
      setBusy(false);
    }
  }

  return <section className="space-y-4" aria-label="System Prompt 审阅工作区">
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border bg-surface-subtle p-4">
      <label className="flex items-center gap-2 text-xs text-muted-foreground">
        <input type="checkbox" checked={!!connection.config.prompt_evolution_enabled} disabled={disabled}
          onChange={() => void toggleAutomatic()} />
        随租户进化策略自动生成，并向 Skill 进化提供当前 Prompt
      </label>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" onClick={() => setRefresh(value => value + 1)}>
          <RefreshCw className="size-4" aria-hidden="true" />刷新
        </Button>
        <Button size="sm" variant="outline" disabled={disabled || generationBusy}
          onClick={() => void act("generate", () => startMAJob(connectionId, "prompt-evolution", { mode: "normalize" }))}>
          规范现有 Prompt
        </Button>
        <Button size="sm" variant="outline" disabled={disabled || generationBusy}
          onClick={() => void act("generate", () => startMAJob(connectionId, "prompt-evolution", { mode: "evolve" }))}>
          从会话生成候选
        </Button>
      </div>
    </div>
    {(actionError || readError) && <p role="alert" className="text-sm text-destructive">{actionError || readError}</p>}
    {(generationBusy || publishing) && <p role="status" className="text-sm text-muted-foreground">
      {publishing ? "正在发布并核对线上版本…" : "正在生成建议，完成后会加入对应基线。"}
    </p>}
    {!base && !readError && <p role="status" className="text-sm text-muted-foreground">正在读取线上 System Prompt…</p>}
    {base && workspace && <>
      <div className="overflow-hidden rounded-xl border">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-surface-subtle px-4 py-3">
          <div className="flex items-center gap-2 text-sm font-semibold">
            <h2>原有 System Prompt</h2>
            <Pill tone="gray">v{base.version}</Pill>
            {manual !== null && <Pill tone="blue">有手动修改</Pill>}
          </div>
          {manual !== null && !stale && <Button size="sm" variant="ghost" disabled={publishing || busy}
            onClick={() => revise(current => ({ ...current, manual: null }))}>撤销手动修改</Button>}
        </div>
        <div className="h-64 [--wb-editor:var(--background)] [--wb-hover:var(--surface-subtle)]">
          <Suspense fallback={<p className="p-4 text-sm text-muted-foreground">加载编辑器…</p>}>
            <CodeEditor path="System Prompt.md" value={working} onCursor={ignoreCursor}
              readOnly={publishing || busy || !connection.enabled}
              onChange={value => revise(current => ({ ...current, manual: value === base.system ? null : value }))} />
          </Suspense>
        </div>
      </div>
      {stale ? <div className="flex flex-wrap items-center gap-3 rounded-xl border p-4" role="alert">
        <span className="text-sm">线上已换到 v{workspace.baseline.version}。旧草稿还在上方，可以先复制手动修改。</span>
        <Button size="sm" variant="outline" onClick={() => setDraft(null)}>放弃旧草稿，加载新基线</Button>
      </div> : <details open className="rounded-xl border">
        <summary className="cursor-pointer bg-surface-subtle px-4 py-3 text-sm font-semibold">
          <span className="ml-1">v{base.version} 合并候选</span>
          <span className="ml-3 font-normal text-muted-foreground">{changes.length} 处建议 · 已勾选 {ids.length} 处</span>
        </summary>
        <div className="space-y-3 border-t p-4">
          {!changes.length && <p className="text-sm text-muted-foreground">
            当前基线暂无建议。可以直接修改上方正文，或生成新建议。
          </p>}
          {workspace.groups.map(group => <details key={group.start} className="overflow-hidden rounded-lg border">
            <summary className="cursor-pointer bg-surface-subtle px-3 py-2 text-sm">
              <span className="ml-1 font-mono">第 {group.first_line}{group.last_line === group.first_line ? "" : `–${group.last_line}`} 行</span>
              <span className="ml-3 text-muted-foreground">{group.edits.length === 1 ? group.edits[0].reason : `${group.edits.length} 条建议修改同一区域`}</span>
            </summary>
            {group.edits.map(change => {
              const checked = ids.includes(change.id);
              const conflict = !checked && chosen.some(item => item.start < change.end && change.start < item.end);
              const prior = [...new Set(change.sources.map(source => source.base_version)
                .filter(version => version && version !== base.version))];
              return <div key={change.id} className="grid grid-cols-[auto_minmax(0,1fr)] gap-3 border-t p-3">
                <input className="mt-1 self-start" type="checkbox" aria-label={`采纳：${change.reason}`}
                  title={conflict ? "请先取消修改同一段的建议" : "采纳此改动"} checked={checked}
                  disabled={disabled || conflict} onChange={() => revise(current => ({
                    ...current, selected: checked ? current.selected.filter(id => id !== change.id)
                      : [...current.selected, change.id],
                  }))} />
                <div className="min-w-0 space-y-2">
                  <p className="text-sm font-medium">{change.reason || "Prompt 改动"}</p>
                  <div className="max-h-72 overflow-auto rounded-md border">
                    {fitsDiff(change.before, change.after) ? <DiffView compact original={change.before} next={change.after} />
                      : <pre className="whitespace-pre-wrap p-3 text-xs">{change.after}</pre>}
                  </div>
                  {conflict && <p className="text-xs text-muted-foreground">和已勾选的建议修改同一段。</p>}
                  {prior.length > 0 && <p className="text-xs text-muted-foreground">
                    来源包含 {prior.map(version => `v${version}`).join("、")}，System Prompt 正文相同。
                  </p>}
                  {change.evidence.length > 0 && <details className="text-xs text-muted-foreground">
                    <summary className="cursor-pointer">来源证据 · {change.evidence.length} 条</summary>
                    <ul className="mt-2 space-y-1">
                      {change.evidence.map(ref => <li key={JSON.stringify(ref)} className="break-words">
                        <a className="underline" href={`?view=dashboard&session_ref=${encodeURIComponent(ref.session_id)}`}>{ref.session_id}</a>
                        ：「{ref.quote}」
                      </li>)}
                    </ul>
                  </details>}
                </div>
              </div>;
            })}
          </details>)}
          {reviewed === null && <p role="alert" className="text-sm text-destructive">
            手动修改与勾选的建议重叠。请撤销相应手动修改或取消该建议。
          </p>}
          {reviewed !== null && reviewed !== base.system && <div className="overflow-hidden rounded-lg border">
            <div className="flex items-center gap-2 border-b bg-surface-subtle px-3 py-2 text-sm font-medium">
              <FileDiff className="size-4" aria-hidden="true" />待发布合并预览
            </div>
            {fitsDiff(base.system, reviewed) ? <div className="max-h-96 overflow-auto">
              <DiffView original={base.system} next={reviewed} />
            </div> : <pre className="max-h-96 overflow-auto whitespace-pre-wrap p-3 text-xs">{reviewed}</pre>}
          </div>}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-muted-foreground">只发布勾选的建议和上方手动修改，合成一个 MA Agent 新版本。</p>
            <Button size="sm" disabled={!canPublish} onClick={() => {
              if (!canPublish || reviewed === null) return;
              void act("publish", () => publishMAPromptWorkspace(connectionId, {
                base_version: base.version, base_sha256: base.sha256, selected_changes: ids,
                manual_system: manual, reviewed_system: reviewed,
              }));
            }}>统一发布</Button>
          </div>
        </div>
      </details>}
      {generation && !generationBusy && <details className="rounded-xl border p-4 text-sm">
        <summary className="cursor-pointer">
          最近一次{generation.mode === "normalize" ? "规范化" : "会话进化"}：
          {labels[generation.result?.status || generation.status] || generation.status}
        </summary>
        <p className="mt-2 text-muted-foreground">{generation.result?.summary || generation.error_code || "已记录"}</p>
      </details>}
      {workspace.publications.length > 0 && <details className="rounded-xl border p-4" open>
        <summary className="cursor-pointer text-sm font-medium">发布记录</summary>
        <ul className="mt-3 space-y-2">
          {workspace.publications.map(run => {
            const result = run.result;
            const error = result?.error_code || run.error_code;
            return <li key={run.job_id} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
              <Pill tone={result?.status === "published" ? "green" : "gray"}>{publicationLabel(run)}</Pill>
              <time>{maTime(run.created_at)}</time>
              {result?.status === "published" && <span>
                基线 v{result.base_version} · 内容：{origin[result.content_source || ""] || "未记录"} · 回放：
                {result.validation_status === "not_run" ? "未运行" : result.validation_status || "未记录"} · 发布人：{result.publisher}
              </span>}
              {error && <span className="text-destructive">{publishErrors[error] || error}</span>}
            </li>;
          })}
        </ul>
      </details>}
      <details className="rounded-xl border p-4">
        <summary className="cursor-pointer text-sm font-medium">查看 System Prompt 参考模板</summary>
        <div className="mt-3"><MarkdownDocument content={workspace.normalization_template} /></div>
      </details>
    </>}
  </section>;
}
