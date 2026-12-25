import { useEffect, useState } from "react";
import { api, getActiveTenantId } from "@/api/client";
import { Button } from "@/components/ui/button";
import { GitMerge, Layers3 } from "lucide-react";
import MergeActivity, { type MergeJob } from "./MergeActivity";
import "./skillConsolidation.css";

type Entry = { name: string; version: number; revision: number; description: string; busy: boolean; reserved_by?: string };
type Connection = { id: string; name: string };
type Catalog = { entries: Entry[]; fingerprint: string; can_create_target: boolean; connections: Connection[] };

const available = (entry: Entry) => !entry.busy && !entry.reserved_by;
export type MergePlan = { target: string; sources: Entry[]; reason: string; requested_by: string;
  connection_id?: string;
  file_plan?: {action:string; reason:string; path?:string; inputs:{id:string}[]}[];
  external_conflicts?:string[];
  dependencies?: {status:string;revision:number;reason?:string;total?:number;
    peers?:{name:string;status:string;reason:string;files?:string[];candidate_id?:string;revision?:number}[]};
  excluded: string[]; route_checks: { id: string; query: string; before: string | null; after: string | null }[] };

export function MergeSummary({ plan, edited = false }: { plan: MergePlan; edited?: boolean }) {
  return <section className="rounded-lg border p-4 space-y-2">
    <strong>归并到 {plan.target}</strong>
    {plan.connection_id && <p>方舟 MA · {plan.connection_id}。发布后，相关成员改用主 Skill，来源 Skill 的历史版本仍可查阅。</p>}
    <p>归入入口：{plan.sources.map(s => `${s.name}${s.version ? ` v${s.version}` : ""}${s.revision ? ` · 候选 r${s.revision}` : ""}`).join("、")}</p>
    <p>{plan.reason}</p>
    {plan.file_plan && <details><summary>项目支持文件处理（{plan.file_plan.length} 项）</summary>
      <ul>{plan.file_plan.map((f,i)=><li key={i}><strong>{{keep:"保留",drop:"移除",write:"改写或新增"}[f.action] ?? f.action}</strong>
        {" "}{f.inputs.map(x=>x.id).join("、")}{f.path && ` → ${f.path}`}：{f.reason}</li>)}</ul></details>}
    {plan.dependencies && <details open><summary>调用方联动 · {({queued:"排队中",running:"逐包检查中",
      partial:"部分待处理",completed:"检查完成",blocked:"未完成"} as Record<string,string>)[plan.dependencies.status] || plan.dependencies.status}</summary>
      {plan.dependencies.reason && <p>{plan.dependencies.reason}</p>}
      {plan.dependencies.peers?.map(p=><div key={p.name} className="py-1"><strong>{p.name}</strong> · {
        p.candidate_id ? <a className="underline" href={`?view=candidates&tenant=${encodeURIComponent(getActiveTenantId())}&candidate=${encodeURIComponent(p.candidate_id)}`}>{p.status==="compatible_draft"?"已有兼容候选":"联动候选"} r{p.revision}</a> :
          p.status==="unchanged" ? "无需改动" : "待处理"}<p>{p.reason}</p></div>)}</details>}
    {!!plan.external_conflicts?.length && <details open={!plan.dependencies}><summary>归并时识别的联动线索</summary>
      <ul>{plan.external_conflicts.map((s,i)=><li key={i}>{s}</li>)}</ul></details>}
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
  const tenant = getActiveTenantId();
  return <MergeWorkspace key={tenant} tenant={tenant} onReady={onReady}/>;
}
type Draft = {open?:boolean; scope?:string; target?:string; newName?:string; sources?:string[]; reason?:string};
function MergeWorkspace({tenant,onReady}:{tenant:string;onReady:(id:string)=>void}) {
  const storage = `te:merge-draft:${tenant}`;
  const [draft] = useState<Draft>(()=>{try{return JSON.parse(sessionStorage.getItem(storage)||"{}")||{};}catch{return {};}});
  const [open, setOpen] = useState(!!draft.open);
  const [catalog, setCatalog] = useState<Catalog>();
  const [connections, setConnections] = useState<Connection[]>([]);
  const [scope, setScope] = useState<string | undefined>(draft.scope);
  const [target, setTarget] = useState(draft.target || "");
  const [newName, setNewName] = useState(draft.newName || "");
  const [sources, setSources] = useState<string[]>(draft.sources || []);
  const [reason, setReason] = useState(draft.reason || "");
  const [receipt,setReceipt]=useState(""),[tick,setTick]=useState(0);
  const [renaming,setRenaming]=useState<MergeJob>(),[rename,setRename]=useState("");
  const [renameError,setRenameError]=useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const path = `/api/skill-consolidation${scope ? `?connection_id=${encodeURIComponent(scope)}` : ""}`;
  useEffect(()=>{try{sessionStorage.setItem(storage,JSON.stringify({open,scope,target,newName,sources,reason}));}catch{/* storage unavailable */}},
    [open,scope,target,newName,sources,reason,storage]);
  const reset=()=>{setTarget("");setNewName("");setSources([]);setReason("");};
  useEffect(() => {
    if (!open) return;
    let current = true;
    setCatalog(undefined); setError("");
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
      const result = await api<{ job_id:string }>(path, {
        method: "POST", body: JSON.stringify({ fingerprint: catalog.fingerprint,
          target: target === "+" ? newName.trim() : target, sources, reason }),
      });
      if (!result.job_id) throw new Error("未收到归并任务记录");
      setReceipt("任务已受理，可在归并记录查看进度。");setTick(n=>n+1);reset();setOpen(false);
    } catch (e) { setError(e instanceof Error ? e.message : "生成失败"); }
    finally { setBusy(false); }
  }
  async function submitRename(){
    if(!renaming || busy)return;
    setBusy(true);setRenameError("");
    try {
      const scopeQuery=renaming.connection_id?`?connection_id=${encodeURIComponent(renaming.connection_id)}`:"";
      const r=await api<{candidate_id:string}>(`/api/skill-consolidation/rename${scopeQuery}`,
        {method:"POST",body:JSON.stringify({candidate_id:renaming.candidate_id, revision:renaming.candidate_revision,target:rename.trim()})});
      setRenaming(undefined);setTick(n=>n+1);onReady(r.candidate_id);
    }catch(e){setRenameError(e instanceof Error?e.message:"更名失败");}finally{setBusy(false);}
  }
  const hasPair = (catalog?.entries.filter(available).length ?? 0) >= 2;
  const validName=(s:string)=>/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(s.trim());
  return <section aria-label="归并 Skill" className="merge-workspace">
    <header className="merge-banner"><span className="merge-symbol"><GitMerge size={22}/></span>
      <div><h3>Skill 归并</h3><p>将相关技能整理为一个主 Skill，审阅后再发布。</p></div>
      <Button variant="outline" size="sm" onClick={()=>setOpen(v=>!v)}>{open?"收起表单":"归并 Skill"}</Button></header>
    {receipt && <p className="merge-notice" role="status">{receipt}</p>}
    {open && <div className="merge-form">
    <fieldset disabled={busy} className="space-y-3">
      {connections.length > 0 && <label>Skill 来源 <select className="ml-2 rounded border px-2 py-1"
        value={scope ?? ""} onChange={e => { setCatalog(undefined); reset(); setScope(e.target.value); }}>
        <option value="">TE 团队库</option>
        {connections.map(c => <option key={c.id} value={c.id}>方舟 MA · {c.name}</option>)}
      </select></label>}
      {scope && <p className="text-sm text-muted-foreground">
        同一方舟连接内归并。生成候选不会改动当前挂载。
      </p>}
      {!catalog && !error && <p role="status">读取 Skill 目录中…</p>}
      {catalog && !hasPair && <p role="status">{catalog.entries.length === 0
        ? scope ? "此连接没有已挂载且可归并的 Skill。" : "团队库没有可参与归并的 Skill 或候选。"
        : "至少需要两个可用的 Skill 入口才能归并。当前可用入口不足。"}</p>}
      {catalog && hasPair && <>
        <div className="merge-columns"><div className="merge-destination"><h4><Layers3 size={16}/> 主 Skill</h4>
        <label>主 Skill 名称 <select value={target} onChange={e => {
          setTarget(e.target.value); setSources(s => s.filter(n => n !== e.target.value));
        }}><option value="">选择 Skill</option>{catalog.entries.map(r =>
          <option key={r.name} disabled={!available(r)} value={r.name}>{r.name}</option>)}
          {catalog.can_create_target && <option value="+">使用全新名称…</option>}</select></label>
        {catalog.can_create_target && target!=="+" && <button type="button" className="merge-link" onClick={()=>setTarget("+")}>＋ 使用全新名称</button>}
        {target === "+" && <label>新名称 <input value={newName}
          onChange={e => setNewName(e.target.value)} placeholder="例如 video-delivery"/></label>}
        <p>{target==="+"?"选至少两个来源，发布时创建新 Skill。":"沿用已有名称时，主 Skill 会保留自己的版本历史。"}</p>
        <label>归并理由<textarea value={reason} rows={3}
          onChange={e=>setReason(e.target.value)} placeholder="归并后共同负责什么？"/></label></div>
        <fieldset className="merge-sources"><legend>来源 Skill · 已选 {sources.length}</legend>{catalog.entries.filter(r => r.name !== target).map(r =>
          <label key={r.name} data-selected={sources.includes(r.name)}>
            <input type="checkbox" disabled={!available(r)} checked={sources.includes(r.name)}
              onChange={e => setSources(e.target.checked ? [...sources, r.name] : sources.filter(n => n !== r.name))}/>
            <span>{r.name} · {[r.version ? `线上 v${r.version}` : "", r.revision ? `候选 r${r.revision}` : "",
              r.reserved_by ? `待归入 ${r.reserved_by}` : r.busy
                ? (catalog.entries.some(s=>s.reserved_by===r.name) ? "已有归并候选" : "当前不可选") : ""].filter(Boolean).join(" · ")}
              <small className="block text-muted-foreground">{r.description}</small></span>
          </label>)}</fieldset></div>
      </>}
      {error && <p role="alert">{error} <button onClick={() => setReload(r => r + 1)}>重新读取目录</button></p>}
      {hasPair && <Button disabled={!target || !sources.length || !reason.trim() || busy ||
        sources.some(n=>!catalog?.entries.some(r=>r.name===n && available(r))) ||
        (target==="+" ? !catalog?.can_create_target || !validName(newName) || sources.length<2 || catalog.entries.some(r=>r.name===newName.trim())
                     : !catalog?.entries.some(r=>r.name===target && available(r)))} onClick={submit}>
        {busy ? "提交中…" : "生成归并候选"}</Button>}
    </fieldset></div>}
    {renaming && <form className="merge-rename" onSubmit={e=>{e.preventDefault();void submitRename();}}>
      <label>为 {renaming.target} 的归并候选更名<input value={rename} onChange={e=>setRename(e.target.value)} placeholder="新主 Skill 名称"/></label>
      <p>将当前合并内容转为新名称的候选，旧候选留在历史中；正式挂载在发布前不变。</p>
      <Button disabled={busy||!validName(rename)||rename.trim()===renaming.target}>保存新名称</Button>
      <button type="button" onClick={()=>setRenaming(undefined)}>取消</button>{renameError && <p role="alert">{renameError}</p>}
    </form>}
    <MergeActivity onReady={onReady} tick={tick} onRename={job=>{setRename("");setRenameError("");setRenaming(job);}}/>
  </section>;
}
