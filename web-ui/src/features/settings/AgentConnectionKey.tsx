import { useState } from "react";
import { api } from "@/api/client";
import { Panel } from "@/components/common";
import { Button } from "@/components/ui/button";
import { getTenantToken } from "@/features/tenants/api/client";

type Discovery = { https_url: string | null; certificate_sha256?: string };
type ConnectionInfo = { url: string; tenant: string; key: string; fingerprint?: string };

export default function AgentConnectionKey({ tenantId }: { tenantId: string }) {
  const [connection, setConnection] = useState<ConnectionInfo | null>(null);
  const [busy, setBusy] = useState(false);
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

  return <Panel title="链接智能体">
    <div className="space-y-3 p-4 text-sm">
      <p>使用当前租户 Key 接入已安装 <code>te-connect</code> 的 Agent。接入没有额外有效期；轮换租户 Key 后需要重新配置。</p>
      <p className="text-muted-foreground">下载并安装 Skill 后，对 Agent 说「安装并配置 TE Skill」。向导会弹出交互式输入框，把下面的字段逐项复制粘贴即可；不要把 Key 发进对话。</p>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" onClick={() => void prepare()} disabled={busy || !tenantId}>
          {busy ? "读取中…" : "查看 Agent 接入信息"}
        </Button>
        <a
          className="text-accent underline"
          href={`/api/client-credentials/skill-package?download=${Date.now()}`}
          onClick={event => {
            event.currentTarget.href = `/api/client-credentials/skill-package?download=${Date.now()}`;
          }}
        >下载 te-connect Skill</a>
      </div>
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
