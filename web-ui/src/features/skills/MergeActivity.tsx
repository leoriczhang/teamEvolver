import { useEffect, useState } from "react";
import { ArrowUpRight, GitMerge, History, RotateCw } from "lucide-react";
import { api } from "@/api/client";

export type MergeJob = { job_id: string; target: string; sources: string[]; connection_id?: string;
  created_at: string; worker_status: string; outcome?: string; candidate_id?: string; candidate_revision?: number;
  candidate_status?: string; reason?: string; error_code?: string };
const labels: Record<string,string> = { queued:"排队中", running:"生成中", retry_wait:"等待重试",
  waiting_external:"等待外部结果", reconciling:"核对中", failed:"生成失败", cancelled:"已取消", stale:"目录已变化",
  blocked:"未生成", no_merge:"无需归并", candidate:"已生成候选", succeeded:"已完成" };
export default function MergeActivity({ onReady, tick, onRename }: {onReady:(id:string)=>void; tick:number;
  onRename:(job:MergeJob)=>void}) {
  const [rows,setRows]=useState<MergeJob[]>([]), [page,setPage]=useState(0), [more,setMore]=useState(false);
  const [error,setError]=useState(""), [refresh,update]=useState(0);
  useEffect(()=>{
    let live=true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const r=await api<{jobs:MergeJob[];has_more:boolean}>(`/api/skill-consolidation/jobs?offset=${20*page}`);
        if(!Array.isArray(r?.jobs))throw new Error("归并记录暂时不可用，请刷新");
        if(live){setRows(r.jobs);setMore(r.has_more);setError("");}
      } catch(e){if(live)setError(e instanceof Error?e.message:"归并记录读取失败");}
      finally {if(live)timer=setTimeout(load,5000);}
    }
    void load();return ()=>{live=false;clearTimeout(timer);};
  },[page,tick,refresh]);
  if (!rows.length && !error && !page) return null;
  return <section className="merge-history" aria-label="归并记录">
    <div className="merge-heading"><span><History size={15}/> 归并记录</span>
      <button aria-label="刷新归并记录" onClick={()=>update(n=>n+1)}><RotateCw size={14}/></button></div>
    {error && <p role="alert">{error}</p>}
    {rows.map(r=>{
      const related = !r.candidate_id && rows.find(j=>j.candidate_status==="open" && j.connection_id===r.connection_id
        && j.target===r.target && j.sources.length===r.sources.length && r.sources.every(s=>j.sources.includes(s)));
      return <article key={r.job_id} className="merge-event">
      <GitMerge size={16} aria-hidden="true"/><div><strong>{r.target}</strong>
      <small>{r.sources.join("、")} → {r.target}</small><small>{new Date(r.created_at).toLocaleString("zh-CN", {hour12:false})}
      {" · "}{r.connection_id ? "方舟 MA" : "团队库"}</small>
      {(r.reason || r.worker_status==="failed") && <p>{r.reason || (r.error_code==="retries_exhausted"
        ? "重试次数已用完，本次未生成候选。" : `任务未生成候选（${r.error_code || "原因未记录"}）`)}</p>}</div>
      <div className="merge-result"><span data-state={r.outcome || r.worker_status}>{labels[r.outcome || r.worker_status] || r.worker_status}</span>
        {r.candidate_status==="open" && <small>待审 · r{r.candidate_revision}</small>}
        {r.candidate_id && <button onClick={()=>onReady(r.candidate_id!)}>查看候选 <ArrowUpRight size={13}/></button>}
        {related && <button onClick={()=>onReady(related.candidate_id!)}>查看同组已有候选 <ArrowUpRight size={13}/></button>}
        {r.connection_id && r.candidate_status==="open" && r.candidate_id && <button onClick={()=>onRename(r)}>更改主 Skill 名称</button>}
      </div>
    </article>;})}
    {(page>0 || more) && <div className="merge-heading"><button disabled={!page} onClick={()=>setPage(n=>n-1)}>上一页</button>
      <button disabled={!more} onClick={()=>setPage(n=>n+1)}>下一页</button></div>}
  </section>;
}
