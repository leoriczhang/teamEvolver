import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { getActiveTenantId } from "@/api/client";
import { getTenantToken } from "@/features/tenants/api/client";
import { useEffect, useState } from "react";
import { saveConnection, type MAConnection, type MAJob } from "./api/client";
import ReplayResources from "./ReplayResources";
import { ArkPlatformSelect, arkBaseUrls, type Platform } from "@/components/ArkPlatformSelect";

export default function ConnectionForm({ connection, onClose, onSaved, replayInSettings = false }: {
  connection?: MAConnection; onClose: () => void; onSaved: (job?: MAJob) => void;
  replayInSettings?: boolean;
}) {
  const [platform, setPlatform] = useState<Platform>("");
  const [draft, setDraft] = useState({
    display_name: connection?.config.display_name || "", entry_agent_id: connection?.config.entry_agent_id || "",
    environment_id: connection?.config.environment_id || "", default_user_id: connection?.config.default_user_id || "",
    ma_base_url: connection?.config.ma_base_url ?? "",
    team_evolver_url: connection?.config.team_evolver_url || "http://127.0.0.1:52010",
    ma_api_key: "", tenant_token: "", vault_ids: (connection?.config.vault_ids || []).join(","),
    replay_enabled: connection?.config.replay_enabled ?? true,
    replay_environment_id: connection?.config.replay_environment_id || "",
    replay_vault_ids: (connection?.config.replay_vault_ids || []).join(","),
    poll_interval_seconds: connection?.config.poll_interval_seconds || 60,
    sync_interval_seconds: connection?.config.sync_interval_seconds || 30,
    user_tag_prefix: connection?.config.user_tag_prefix || "te-user:",
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const tenantId = getActiveTenantId();
  const [tenantKeyStatus, setTenantKeyStatus] = useState<"loading" | "saved" | "manual">(
    tenantId && !connection ? "loading" : "manual",
  );
  useEffect(() => {
    if (!tenantId || connection) return;
    let cancelled = false;
    getTenantToken(tenantId).then(result => {
      if (cancelled) return;
      if (result.agent_token) {
        setDraft(value => ({ ...value, tenant_token: value.tenant_token || result.agent_token! }));
        setTenantKeyStatus("saved");
      } else {
        setTenantKeyStatus("manual");
      }
    }).catch(() => {
      if (!cancelled) setTenantKeyStatus("manual");
    });
    return () => { cancelled = true; };
  }, [tenantId, connection]);
  const list = (text: string) => text.split(",").map(v => v.trim()).filter(Boolean);
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError(""); setBusy(true);
    try {
      if (!connection && !platform) throw new Error("请选择 MA 平台");
      if (!connection && (!draft.ma_api_key.trim() || !draft.tenant_token.trim())) {
        throw new Error("请填写 MA Key 和当前租户 Key");
      }
      const { ma_base_url, replay_enabled, replay_environment_id, replay_vault_ids, ...settings } = draft;
      const result = await saveConnection({
        ...settings, expected_revision: connection?.revision || 0,
        ...(!connection && { provider: `${platform}-managed-agents` }),
        ...(ma_base_url.trim() && { ma_base_url: ma_base_url.trim() }),
        vault_ids: list(draft.vault_ids),
        ...(!replayInSettings && { replay_enabled, replay_environment_id, replay_vault_ids: list(replay_vault_ids) }),
      }, connection?.connection_id);
      setDraft(value => ({ ...value, ma_api_key: "", tenant_token: "" }));
      onSaved("job_id" in result ? result : undefined);
    } catch (e) { setError(e instanceof Error ? e.message : "保存失败"); }
    finally { setBusy(false); }
  }
  const field = (key: keyof typeof draft, label: string, type = "text", required = true) => (
    <label className="block text-xs font-medium" key={key}>{label}
      <Input className="mt-1" type={type} required={required} value={String(draft[key])}
        autoComplete={type === "password" ? "new-password" : "off"}
        disabled={!!connection && ["entry_agent_id", "ma_base_url"].includes(key)}
        onChange={e => setDraft(v => ({ ...v, [key]: e.target.value }))} />
    </label>
  );
  const tenantKeyField = () => field("tenant_token",
    connection ? "租户 Key（留空保留）" : "当前租户 Key（tevt_）", "text", !connection && tenantKeyStatus === "manual");
  return <Dialog open onOpenChange={open => !open && onClose()}>
    <DialogContent className="max-h-[90vh] overflow-auto sm:max-w-[640px]">
      <DialogHeader>
        <DialogTitle>{connection ? "编辑 MA 连接" : "接入 Managed Agent"}</DialogTitle>
        <DialogDescription>{connection
          ? "凭证留空会保留原值。"
          : "选择平台并填写连接信息。保存后，TE 会自动发现成员和 Skill。"}</DialogDescription>
      </DialogHeader>
      <form onSubmit={submit} className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          {!connection && <ArkPlatformSelect label="MA 平台" value={platform} onChange={p => {
            if (p !== "volcengine" && p !== "byteplus") return;
            setPlatform(p);
            setDraft(v => ({ ...v, ma_base_url: arkBaseUrls[p], ma_api_key: "" }));
          }} />}
          {field("display_name", "连接名称")}
          {field("entry_agent_id", "入口 Agent ID")}
          {field("ma_api_key", connection ? "MA Key（留空保留）" : "MA Key", "password", !connection)}
        </div>
        {!connection && (tenantKeyStatus === "manual" ? <div className="space-y-1">
          {tenantKeyField()}
          <p className="text-xs text-muted-foreground">未能自动读取租户 Key，可在「会话接入 → Runtime 主动上报」查看；也可粘贴原 Key。</p>
        </div> : <p role="status" className="text-xs text-muted-foreground">
          {tenantKeyStatus === "saved" ? "已读取当前租户 Key，保存时自动复用。" : "正在读取当前租户 Key…"}
        </p>)}
        <details className="rounded-lg border p-3">
          <summary className="cursor-pointer text-sm font-semibold">高级设置</summary>
          <p className="mt-2 text-xs text-muted-foreground">通常可保持默认。API 地址随平台填入，业务环境会从近期会话识别。</p>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            {field("ma_base_url", "MA API 地址", "text", false)}
            {field("environment_id", "业务 Environment ID", "text", false)}
            {field("default_user_id", "默认归属用户 ID（可选）", "text", false)}
            {connection && tenantKeyField()}
            {field("team_evolver_url", "本系统 pull 地址")}
            {field("vault_ids", "业务 Vault ID（逗号分隔）", "text", false)}
            {field("user_tag_prefix", "用户标签前缀")}
            {(["poll_interval_seconds", "sync_interval_seconds"] as const).map((key, index) =>
              <label key={key} className="text-xs">{index ? "同步间隔（秒）" : "采集间隔（秒）"}
                <Input type="number" min={15} max={86400} value={draft[key]} className="mt-1"
                  onChange={e => setDraft(v => ({ ...v, [key]: Number(e.target.value) }))} /></label>)}
          </div>
          <p className="mt-2 text-xs text-muted-foreground">默认归属仅在确认提交人时填写；无法识别时，留空会显示「未知提交人」。</p>
          {!replayInSettings && <div className="mt-3 space-y-2 border-t pt-3">
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={draft.replay_enabled}
                onChange={e => setDraft(v => ({ ...v, replay_enabled: e.target.checked }))} />启用隔离 MA True Replay
            </label>
            {draft.replay_enabled && <ReplayResources connection={connection} />}
          </div>}
        </details>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <div className="flex justify-end gap-2"><Button type="button" variant="outline" onClick={onClose}>取消</Button>
          <Button disabled={busy || tenantKeyStatus === "loading"} type="submit">
            {busy ? "保存中…" : connection ? "保存配置" : "保存并发现资源"}</Button></div>
      </form>
    </DialogContent>
  </Dialog>;
}
