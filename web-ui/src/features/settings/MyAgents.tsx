import { useEffect, useState } from "react";
import { sha256 } from "@noble/hashes/sha256";
import { bytesToHex } from "@noble/hashes/utils";
import { api } from "@/api/client";
import { Panel } from "@/components/common";
import { Button } from "@/components/ui/button";
import { fmtTime } from "@/lib/format";
import ConnectedAgents from "./ConnectedAgents";

type Credential = { credential_id: string; label: string; expires_at: string };
const endpoint = "/api/client-credentials";

export default function MyAgents({ tenantId, userId }: { tenantId: string; userId: string }) {
  const [label, setLabel] = useState("");
  const [keys, setKeys] = useState<Credential[]>([]);
  const [issued, setIssued] = useState<{ id: string; token: string }>();
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [secureUrl, setSecureUrl] = useState("");
  useEffect(() => {
    let active = true;
    api<{ items: Credential[] }>(endpoint).then(data => { if (active) setKeys(data.items); })
      .catch(e => { if (active) setError(e.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [tenantId, userId]);

  async function issue() {
    setBusy(true); setError(""); setSecureUrl("");
    try {
      const hint = await api<{ https_url?: string }>("/api/agent-connect");
      if (hint.https_url && new URL(hint.https_url).origin !== location.origin) {
        const url = new URL(hint.https_url);
        if (url.protocol === "https:") {
          url.searchParams.set("view", "my-agents"); url.searchParams.set("tenant", tenantId);
          setSecureUrl(url.href);
        }
        throw new Error("请在部署方公布的控制台地址生成个人 Key。");
      }
      const bytes = crypto.getRandomValues(new Uint8Array(32));
      const token = "tevc_" + btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
      const digest = bytesToHex(sha256(token));
      const row = await api<Credential>(endpoint, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ label: label.trim() || "我的设备", token_hash: digest }) });
      setKeys(prev => [row, ...prev]); setIssued({ id: row.credential_id, token }); setLabel("");
    } catch (e) { setError(e instanceof Error ? e.message : "生成个人 Key 失败"); }
    finally { setBusy(false); }
  }
  async function revoke(id: string) {
    setBusy(true); setError("");
    try {
      await api(`${endpoint}/${encodeURIComponent(id)}`, { method: "DELETE" });
      setKeys(prev => prev.filter(k => k.credential_id !== id));
      if (issued?.id === id) setIssued(undefined);
    } catch (e) { setError(e instanceof Error ? e.message : "撤销失败"); }
    finally { setBusy(false); }
  }

  return <div className="mx-auto grid max-w-5xl gap-5 p-5 text-sm">
    <Panel title="连接本机 Agent"><div className="space-y-4 p-4">
      <p>1. <a className="text-accent underline" href={`${endpoint}/skill-package`}>下载 te-connect Skill</a>，安装后对 Agent 说「安装并配置 TE Skill」。已安装旧版的设备请先更新。</p>
      <p>2. 在本机配置窗口填写以下信息，选择 Runtime 后保存。个人 Key 只用于此租户的本人账号，90 天内有效。</p>
      <dl className="grid gap-2 rounded-lg border p-3">{[["TE 地址", location.origin], ["租户 ID", tenantId], ["Agent 用户 ID", userId]].map(([name, value]) =>
        <div key={name} className="flex gap-3"><dt className="w-24 text-muted-foreground">{name}</dt><dd className="select-all break-all font-mono">{value}</dd></div>)}</dl>
      <div className="flex flex-wrap items-center gap-2">
        <input aria-label="设备备注" placeholder="设备备注，如工作笔记本" className="rounded border bg-background px-3 py-2" maxLength={120} value={label} onChange={e => setLabel(e.target.value)} />
        <Button disabled={busy || loading} onClick={issue}>生成个人 Key</Button>
      </div>
      {issued && <div className="space-y-2 rounded-lg border p-3">
        <p>复制到本机向导的「接入 Key」。离开此页后不能再次查看。</p>
        <input aria-label="个人 Key" className="w-full rounded border bg-background p-2 font-mono" readOnly value={issued.token} onFocus={e => e.target.select()} />
        <Button size="sm" variant="outline" onClick={() => setIssued(undefined)}>收起 Key</Button>
      </div>}
      <p>3. 保存成功后，刷新下方「已接入的智能体」核对机器和 Runtime。</p>
      {error && <p role="alert">{error} {secureUrl && <a className="underline" href={secureUrl}>打开 HTTPS 控制台</a>}</p>}
    </div></Panel>
    <ConnectedAgents tenantId={tenantId} currentUserId={userId} mine />
    <Panel title="我的接入凭证"><div className="space-y-2 p-4">
      <p className="text-muted-foreground">撤销后，使用该 Key 的设备不能继续同步和上报。设备的历史接入记录会保留。</p>
      {keys.map(k => <div key={k.credential_id} className="flex flex-wrap items-center justify-between gap-2 border-t py-2">
        <span>{k.label} · 到期 {fmtTime(k.expires_at)}</span>
        <Button size="sm" variant="outline" disabled={busy} onClick={() => revoke(k.credential_id)}>撤销</Button>
      </div>)}
    </div></Panel>
  </div>;
}
