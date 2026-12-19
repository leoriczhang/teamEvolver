import { useState } from "react";
import { api, ApiError } from "@/api/client";
import { AgentRuntimeMark, agentRuntimeLabel, teConnectRuntimeIds } from "@/components/AgentRuntimeMark";
import { Panel, Pill } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import TenantKeyViewer from "@/features/tenants/TenantKeyViewer";
import AgentConnectionKey from "./AgentConnectionKey";
import ConnectedAgents from "./ConnectedAgents";

type Receipt = { ingestion_id: string; external_id: string; status: string; session_id: string | null; original: boolean };
const statusLabels: Record<string, string> = {
  accepted: "已受理，等待处理", processing: "处理中", archived: "已归档",
  failed: "处理失败", skipped: "已跳过", duplicate: "重复上报",
};

export default function RuntimeIntake({ tenantId, currentUserId }: { tenantId: string; currentUserId?: string }) {
  const [sessionId, setSessionId] = useState("");
  const [userId, setUserId] = useState("");
  const [items, setItems] = useState<Receipt[]>([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const endpoint = `${window.location.origin}/ingest_session`;
  const example = `curl --fail-with-body -X POST '${endpoint}' \\
  -H "Authorization: Bearer $TEAMEVOLVER_TENANT_TOKEN" \\
  -H 'Content-Type: application/json' \\
  -d '{
    "schema_version": "teamevolver.agent-session.v2",
    "protocol_version": "2.0",
    "session_id": "task-001",
    "runtime": {"type": "my-agent"},
    "runtime_context": {"user_id": "alice"},
    "turns": [{"turn_num": 1, "prompt_text": "分析成本", "response_text": "成本报告已完成。"}]
  }'`;

  async function checkArchive() {
    if (!sessionId.trim() || !userId.trim() || busy) return;
    setBusy(true); setItems([]); setMessage("");
    try {
      const params = new URLSearchParams({ external_id: sessionId, user_id: userId });
      const result = await api<{ items: Receipt[] }>(`/api/session-intake/push-status?${params}`);
      setItems(result.items);
    } catch (error) {
      setMessage(error instanceof ApiError && error.status === 404
        ? "在当前租户下没有找到这组 Session ID 和用户 ID 的上报记录。"
        : error instanceof Error ? error.message : "查询归档失败");
    } finally { setBusy(false); }
  }

  async function copyExample() {
    try { await navigator.clipboard.writeText(example); setCopied(true); }
    catch { setCopied(false); }
  }
  return <div className="mx-auto max-w-[1170px] space-y-5 px-5 pb-5 pt-2.5">
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1.5 px-1 py-0.5 text-xs leading-4">
        <h2 id="supported-agent-runtimes" className="shrink-0 font-medium text-muted-foreground">支持的智能体</h2>
        <ul aria-labelledby="supported-agent-runtimes"
          className="flex min-w-0 flex-[1_1_22rem] flex-wrap gap-x-1.5 gap-y-1.5">
          {teConnectRuntimeIds.map(runtime => <li key={runtime} className="inline-flex items-center gap-[3px] whitespace-nowrap">
            <AgentRuntimeMark runtime={runtime} size="xs" />
            <span>{agentRuntimeLabel(runtime)}</span>
          </li>)}
        </ul>
      </div>
      <ConnectedAgents tenantId={tenantId} currentUserId={currentUserId} />
    </div>
    <AgentConnectionKey key={tenantId} tenantId={tenantId} />
    <Panel title="接入凭证">
      <div className="p-4 text-sm">
        <p>用当前租户 Key 鉴权，在请求中传入稳定的 <code>runtime_context.user_id</code>。无需注册 Agent。</p>
        <TenantKeyViewer tenantId={tenantId} manage />
      </div>
    </Panel>
    <Panel title="上报 Session" extra={<Button variant="outline" size="sm" onClick={() => void copyExample()}>{copied ? "已复制" : "复制示例"}</Button>}>
      <div className="space-y-3 p-4 text-sm">
        <p className="text-muted-foreground">在 Agent Runtime 执行。先把租户 Key 放入 <code>TEAMEVOLVER_TENANT_TOKEN</code>，并为每项任务指定唯一的 Session ID；重试沿用原 ID。</p>
        <pre className="overflow-x-auto rounded-lg border bg-background p-4 text-xs leading-relaxed"><code>{example}</code></pre>
      </div>
    </Panel>
    <Panel title="核对会话归档">
      <form className="space-y-3 p-4" onSubmit={event => { event.preventDefault(); void checkArchive(); }}>
        <div className="flex flex-wrap gap-2">
          <Input className="w-full max-w-md" aria-label="上报的 Session ID" placeholder="填写上报时使用的 Session ID"
            value={sessionId} disabled={busy} onChange={event => { setSessionId(event.target.value); setItems([]); setMessage(""); }} />
          <Input className="max-w-[220px]" aria-label="上报的用户 ID" placeholder="填写上报的用户 ID"
            value={userId} disabled={busy} onChange={event => { setUserId(event.target.value); setItems([]); setMessage(""); }} />
          <Button type="submit" disabled={busy || !sessionId.trim() || !userId.trim()}>{busy ? "查询中…" : "查询归档"}</Button>
        </div>
        {message && <p role="status" className="text-sm text-muted-foreground">{message}</p>}
        {!!items.length && <ul className="space-y-2 text-sm" aria-live="polite">{items.map(item => <li
          key={`${item.ingestion_id}:${item.session_id || ""}`} className="flex flex-wrap items-center gap-2">
          <span className="break-all font-mono">{item.external_id}</span>
          <Pill tone={item.session_id ? "green" : item.status === "failed" ? "amber" : "gray"}>
            {item.original && items.length > 1 ? "已拆分" : statusLabels[item.status] || item.status}
          </Pill>
          {item.session_id && <a className="text-accent underline" href={`?${new URLSearchParams({
            view: "dashboard", tenant: tenantId, session_ref: item.session_id,
          })}`}>打开归档</a>}
        </li>)}</ul>}
      </form>
    </Panel>
  </div>;
}
