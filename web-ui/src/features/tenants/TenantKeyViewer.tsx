import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { getTenantToken, importTenantToken, rotateTenantToken } from "@/features/tenants/api/client";
import { Copy, KeyRound, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

export default function TenantKeyViewer({ tenantId, manage = false }: { tenantId: string; manage?: boolean }) {
  const [open, setOpen] = useState(false);
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const [original, setOriginal] = useState("");
  const [missing, setMissing] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const request = useRef(0);

  useEffect(() => {
    setOpen(false); setToken(""); setBusy(false); setError(""); setCopied(false); setMissing(false); setOriginal("");
    return () => { request.current += 1; };
  }, [tenantId]);

  async function reveal() {
    const current = ++request.current;
    setOpen(true); setBusy(true); setError(""); setCopied(false); setMissing(false);
    try {
      const result = await getTenantToken(tenantId);
      if (current !== request.current) return;
      setToken(result.agent_token || "");
      if (!result.available) {
        setMissing(true);
        setError(manage ? "当前租户 Key 尚未留存。" : "当前租户 Key 尚未留存，可在「会话接入 → Runtime 主动上报」保存原 Key。");
      }
    } catch (e) {
      if (current === request.current) setError(e instanceof Error ? e.message : "读取 Key 失败");
    } finally {
      if (current === request.current) setBusy(false);
    }
  }

  async function changeKey(rotate: boolean) {
    if (rotate && !window.confirm("轮换后旧租户 Key 立即失效，确认继续？")) return;
    const current = ++request.current;
    setBusy(true); setError(""); setCopied(false);
    try {
      const result = rotate ? await rotateTenantToken(tenantId) : await importTenantToken(tenantId, original.trim());
      if (current === request.current) { setToken(result.agent_token || ""); setMissing(false); setOriginal(""); }
    } catch (reason) {
      if (current === request.current) setError(reason instanceof Error ? reason.message : "保存 Key 失败");
    } finally { if (current === request.current) setBusy(false); }
  }

  async function copy() {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(token);
        setCopied(true);
        return;
      }
    } catch { /* HTTP deployments can use the selected input below. */ }
    input.current?.focus();
    input.current?.select();
    try {
      if (document.execCommand?.("copy")) { setCopied(true); return; }
    } catch { /* Keep the input selected for manual copying. */ }
    setError("复制失败，请选中 Key 手动复制。");
  }

  return <div className="mt-3 space-y-3">
    {!open ? <Button size="sm" variant="outline" disabled={!tenantId} onClick={reveal}>
      <KeyRound className="size-4" />查看租户 Key
    </Button> : <div className="space-y-3 rounded-lg border bg-background p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-medium">当前租户 Key</span>
        <Button size="sm" variant="ghost" onClick={() => {
          request.current += 1; setOpen(false); setToken(""); setBusy(false);
        }}><X className="size-4" />收起</Button>
      </div>
      {token && <p className="text-xs text-muted-foreground">此 Key 已保存，可随时查看、复制并复用。</p>}
      {busy && <p role="status" className="text-xs text-muted-foreground">正在读取 Key…</p>}
      {token && <div className="flex gap-2">
        <Input ref={input} aria-label="当前租户 Key" type="text" readOnly value={token}
          className="font-mono text-xs" onFocus={e => e.target.select()} />
        <Button size="sm" variant="outline" onClick={copy}><Copy className="size-4" />{copied ? "已复制" : "复制"}</Button>
      </div>}
      {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
      {manage && tenantId !== "default" && missing && <div className="flex flex-wrap gap-2">
        <Input className="max-w-sm" aria-label="原租户 Key" placeholder="原租户 Key（tevt_）"
          type="password" value={original} onChange={event => setOriginal(event.target.value)} />
        <Button size="sm" variant="outline" disabled={busy || !original.trim()} onClick={() => void changeKey(false)}>保存原 Key</Button>
      </div>}
      {manage && tenantId !== "default" && (token || missing) &&
        <Button size="sm" variant="outline" disabled={busy} onClick={() => void changeKey(true)}>轮换租户 Key</Button>}
    </div>}
  </div>;
}
