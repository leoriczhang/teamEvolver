import { useEffect, useState } from "react";
import { api } from "@/api/client";
import { Button } from "@/components/ui/button";
import { runSkillCommand } from "./api/skillJobs";

type Entry = { name: string; version: number; revision: number; description: string; busy: boolean; reserved_by?: string };
type Connection = { id: string; name: string };
type Catalog = { entries: Entry[]; fingerprint: string; can_create_target: boolean; connections: Connection[] };

const available = (entry: Entry) => !entry.busy && !entry.reserved_by;
export type MergePlan = { target: string; sources: Entry[]; reason: string; requested_by: string;
  connection_id?: string;
  excluded: string[]; route_checks: { id: string; query: string; before: string | null; after: string | null }[] };

export function MergeSummary({ plan, edited = false }: { plan: MergePlan; edited?: boolean }) {
  return <section className="rounded-lg border p-4 space-y-2">
    <strong>归并到 {plan.target}</strong>
    {plan.connection_id && <p>方舟 MA · {plan.connection_id}。发布后，相关成员改用保留入口，来源 Skill 的历史版本仍可查阅。</p>}
    <p>归入入口：{plan.sources.map(s => `${s.name}${s.version ? ` v${s.version}` : ""}${s.revision ? ` · 候选 r${s.revision}` : ""}`).join("、")}</p>
    <p>{plan.reason}</p>
    {plan.excluded.length > 0 && <p>未并入：{plan.excluded.join("；")}</p>}
    <details><summary>生成时的历史问题路由对照（{plan.route_checks.length} 条）</summary>
      <p className="text-sm">{edited ? "正文已有人工修订，以下仅对应初稿。" : "按两份目录的描述选入口；结果不代表实际任务回放通过。"}</p>
      {plan.route_checks.length ? <table><thead><tr><th>原问题</th><th>归并前</th><th>归并后</th></tr></thead>
        <tbody>{plan.route_checks.map(r => <tr key={r.id}><td>{r.query}</td><td>{r.before ?? "无匹配"}</td><td>{r.after ?? "无匹配"}</td></tr>)}</tbody></table>
        : <p>没有可核对的历史问题。</p>}
    </details>
  </section>;
}

export default function SkillConsolidation({ onReady }: { onReady: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  const [catalog, setCatalog] = useState<Catalog>();
  const [connections, setConnections] = useState<Connection[]>([]);
  const [scope, setScope] = useState<string | undefined>();
  const [target, setTarget] = useState("");
  const [newName, setNewName] = useState("");
  const [sources, setSources] = useState<string[]>([]);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const path = `/api/skill-consolidation${scope ? `?connection_id=${encodeURIComponent(scope)}` : ""}`;
  useEffect(() => {
    if (!open) return;
    let current = true;
    setCatalog(undefined); setTarget(""); setNewName(""); setSources([]); setError("");
    api<Catalog>(path).then(r => {
      if (!current) return;
      setConnections(r.connections);
      if (scope === undefined && r.entries.length === 0 && r.connections.length === 1) {
        setScope(r.connections[0].id);
      } else {
        setCatalog(r);
      }
    })
      .catch(e => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [open, path, reload, scope]);
  async function submit() {
    if (!catalog || busy) return;
    setBusy(true); setError("");
    try {
      const result = await runSkillCommand<{ candidate_id?: string; reason?: string }>(path, {
        method: "POST", body: JSON.stringify({ fingerprint: catalog.fingerprint,
          target: target === "+" ? newName.trim() : target, sources, reason }),
      });
      if (!result.candidate_id) throw new Error(result.reason || "未生成归并候选");
      setOpen(false); onReady(result.candidate_id);
    } catch (e) { setError(e instanceof Error ? e.message : "生成失败"); }
    finally { setBusy(false); }
  }
  if (!open) return <Button variant="outline" size="sm" onClick={() => {
    setCatalog(undefined); setScope(undefined); setConnections([]); setReason(""); setOpen(true);
  }}>归并 Skill</Button>;
  const hasPair = (catalog?.entries.filter(available).length ?? 0) >= 2;
  return <section aria-label="归并 Skill" className="space-y-3 rounded-lg border p-4">
    <h3 className="font-semibold">归并 Skill</h3>
    <fieldset disabled={busy} className="space-y-3">
      {connections.length > 0 && <label>Skill 来源 <select className="ml-2 rounded border px-2 py-1"
        value={scope ?? ""} onChange={e => { setCatalog(undefined); setReason(""); setScope(e.target.value); }}>
        <option value="">TE 团队库</option>
        {connections.map(c => <option key={c.id} value={c.id}>方舟 MA · {c.name}</option>)}
      </select></label>}
      {scope && <p className="text-sm text-muted-foreground">
        只能归并同一方舟 MA 连接内已挂载的 Skill。发布后，相关成员改用保留入口，来源 Skill 的历史版本会保留。
      </p>}
      {!catalog && !error && <p role="status">读取 Skill 目录中…</p>}
      {catalog && !hasPair && <p role="status">{catalog.entries.length === 0
        ? scope ? "此连接没有已挂载且可归并的 Skill。" : "团队库没有可参与归并的 Skill 或候选。"
        : "至少需要两个可用的 Skill 入口才能归并。当前可用入口不足。"}</p>}
      {catalog && hasPair && <>
        <p>选一个保留入口，再勾选要归入的 Skill。发布归并候选后，来源入口才会撤下。</p>
        <label>保留入口 <select value={target} onChange={e => {
          setTarget(e.target.value); setSources(s => s.filter(n => n !== e.target.value));
        }}><option value="">选择 Skill</option>{catalog.entries.map(r =>
          <option key={r.name} disabled={!available(r)} value={r.name}>{r.name}</option>)}
          {catalog.can_create_target && <option value="+">为共同任务命名新入口</option>}</select></label>
        {target === "+" && <label>新入口名称 <input className="border p-1" value={newName}
          onChange={e => setNewName(e.target.value)} placeholder="例如 customer-agent-delivery"/></label>}
        <fieldset><legend>归入这个入口</legend>{catalog.entries.filter(r => r.name !== target).map(r =>
          <label key={r.name} className="flex items-start gap-2 py-1">
            <input type="checkbox" disabled={!available(r)} checked={sources.includes(r.name)}
              onChange={e => setSources(e.target.checked ? [...sources, r.name] : sources.filter(n => n !== r.name))}/>
            <span>{r.name} · {[r.version ? `线上 v${r.version}` : "", r.revision ? `候选 r${r.revision}` : "", r.reserved_by ? `待归入 ${r.reserved_by}` : r.busy ? "处理中" : ""].filter(Boolean).join(" · ")}
              <small className="block text-muted-foreground">{r.description}</small></span>
          </label>)}</fieldset>
        <label className="block">归并理由<textarea className="block w-full border p-2" value={reason}
          onChange={e => setReason(e.target.value)} placeholder="这些入口共同完成什么任务？哪些内容应排除？"/></label>
      </>}
      {error && <p role="alert">{error} <button onClick={() => setReload(r => r + 1)}>重新读取目录</button></p>}
      {hasPair && <Button disabled={!target || !sources.length || !reason.trim() || busy ||
        (target === "+" && (!newName.trim() || sources.length < 2 || catalog?.entries.some(r => r.name === newName.trim())))} onClick={submit}>
        {busy ? "正在生成归并候选…" : "生成归并候选"}</Button>}{" "}
      <Button variant="ghost" onClick={() => setOpen(false)}>关闭</Button>
    </fieldset>
  </section>;
}
