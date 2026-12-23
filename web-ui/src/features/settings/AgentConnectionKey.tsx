import { useState } from "react";
import { api, tenantHeaders } from "@/api/client";
import { Panel } from "@/components/common";
import { Button } from "@/components/ui/button";
import { getTenantToken } from "@/features/tenants/api/client";
import AgentProfileHelp from "./AgentProfileHelp";

type Discovery = { https_url: string | null; certificate_sha256?: string };
type ConnectionInfo = { url: string; tenant: string; key: string; fingerprint?: string };

export default function AgentConnectionKey({ tenantId }: { tenantId: string }) {
  const [connection, setConnection] = useState<ConnectionInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [message, setMessage] = useState("");
  const [secureUrl, setSecureUrl] = useState("");

  async function prepare() {
    if (!tenantId || busy) return;
    setBusy(true); setConnection(null); setMessage(""); setSecureUrl("");
    try {
      const hint = await api<Discovery>("/api/agent-connect");
      const advertised = hint.https_url ? new URL(hint.https_url) : null;
      const current = new URL(window.location.origin);
      if (advertised && advertised.origin !== current.origin) {
        if (advertised.protocol === "https:" && current.protocol !== "https:") {
          advertised.searchParams.set("tenant", tenantId);
          setSecureUrl(advertised.toString());
          setMessage("请从 HTTPS 控制台复制明文接入信息。");
        } else {
          setMessage("请从部署方公布的地址复制明文接入信息。");
        }
        return;
      }
      const url = advertised ?? current;
      const key = await getTenantToken(tenantId);
      if (key.tenant_id !== tenantId || !key.agent_token?.startsWith("tevt_")) {
        setMessage("当前租户没有可复用的 Key，请在下方查看或保存原 Key。");
        return;
      }
      const pin = hint.certificate_sha256;
      setConnection({ url: url.href, tenant: tenantId, key: key.agent_token,
        ...(pin && /^[a-f0-9]{64}$/.test(pin) ? { fingerprint: pin } : {}) });
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "读取接入信息失败。");
    } finally { setBusy(false); }
  }

  const fields = connection ? [
    { label: "TE 地址", key: "TE_URL", value: connection.url },
    { label: "租户 ID", key: "TE_TENANT", value: connection.tenant },
    { label: "租户 Key", key: "TE_KEY", value: connection.key },
    ...(connection.fingerprint ? [{ label: "证书指纹", key: "TE_FINGERPRINT", value: connection.fingerprint }] : []),
  ] : [];

  async function copyText(value: string) {
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(value);
        return true;
      } catch {
        // Insecure HTTP pages cannot use the async Clipboard API; fall back below.
      }
    }
    const textarea = document.createElement("textarea");
    textarea.value = value;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.left = "-9999px";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    let copied = false;
    try {
      copied = document.execCommand("copy");
    } catch {
      copied = false;
    }
    document.body.removeChild(textarea);
    return copied;
  }

  async function copy(value: string, label: string) {
    if (await copyText(value)) {
      setMessage(`已复制${label}。请在 Agent 的配置向导输入框中粘贴。`);
    } else {
      setMessage("未能访问剪贴板，请手动选中对应内容复制。");
    }
  }

  async function copyAll() {
    const text = fields.map(field => `${field.key}=${field.value}`).join("\n");
    await copy(text, "全部接入信息");
  }

  async function downloadPackage() {
    if (!tenantId || downloading) return;
    setDownloading(true); setMessage(""); setSecureUrl("");
    try {
      const path = `/api/tenants/${encodeURIComponent(tenantId)}/agent-skill-package`;
      const response = await fetch(path, {
        headers: tenantHeaders(path, { "X-Tenant-Id": tenantId }), cache: "no-store",
        signal: AbortSignal.timeout(20_000),
      });
      if (!response.ok) {
        const error = await response.json().catch(() => null);
        throw new Error(typeof error?.detail === "string" ? error.detail : "下载接入包失败。");
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `te-connect-${tenantId}.zip`;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "下载接入包失败。");
    } finally { setDownloading(false); }
  }

  return <Panel title="链接智能体">
    <div className="space-y-3 p-4 text-sm">
      <p>下载租户接入包并发给成员。成员安装后，对 Agent 说「安装并配置 TE Skill」，填写自己的账号并选择配置即可。</p>
      <p className="text-muted-foreground">包内已预填 TE 地址、当前租户、租户 Key 和已配置的证书指纹。</p>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" onClick={() => void downloadPackage()} disabled={downloading || !tenantId}>
          {downloading ? "下载中…" : "下载租户接入包"}
        </Button>
        <Button type="button" variant="outline" onClick={() => void prepare()} disabled={busy || !tenantId}>
          {busy ? "读取中…" : "查看 Agent 接入信息"}
        </Button>
      </div>
      <AgentProfileHelp />
      {connection && <div className="space-y-3">
        <dl className="divide-y rounded-md border">
          {fields.map(field => <div key={field.key} className="flex flex-wrap items-center gap-3 px-3 py-2">
            <dt className="w-24 shrink-0 text-muted-foreground">{field.label}</dt>
            <dd className="min-w-0 flex-1 break-all font-mono text-xs">{field.value}</dd>
            <Button type="button" variant="outline" size="sm" onClick={() => void copy(field.value, field.label)}>
              复制{field.label}
            </Button>
          </div>)}
        </dl>
        <p className="text-muted-foreground">Agent 用户 ID 默认使用本机用户名，可在向导中修改。</p>
        <div className="flex flex-wrap gap-2">
          <Button type="button" onClick={() => void copyAll()}>复制全部接入信息</Button>
          <Button type="button" variant="ghost" onClick={() => setConnection(null)}>收起</Button>
        </div>
      </div>}
      {message && <p role="status">{message} {secureUrl &&
        <a className="underline" href={secureUrl} target="_blank" rel="noreferrer">打开 HTTPS 控制台</a>}</p>}
    </div>
  </Panel>;
}
