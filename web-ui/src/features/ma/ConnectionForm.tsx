import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { getActiveTenantId } from "@/api/client";
import { getTenantToken } from "@/features/tenants/api/client";
import { useEffect, useState } from "react";
import { saveConnection, type MAConnection, type MAJob } from "./api/client";
import ReplayResources from "./ReplayResources";
import { ArkPlatformSelect, arkBaseUrls, type Platform } from "@/components/ArkPlatformSelect";

export default function ConnectionForm({ connection, onClose, onSaved }: {
  connection?: MAConnection; onClose: () => void; onSaved: (job?: MAJob) => void;
}) {
  const [platform, setPlatform] = useState<Platform>("");
  const [draft, setDraft] = useState({
    display_name: connection?.config.display_name || "", entry_agent_id: connection?.config.entry_agent_id || "",
    environment_id: connection?.config.environment_id || "", default_user_id: connection?.config.default_user_id || "",
    ma_base_url: connection?.config.ma_base_url ?? "",
    team_evolver_url: connection?.config.team_evolver_url || "http://127.0.0.1:52010",
    ma_api_key: "", tenant_token: "", vault_ids: (connection?.config.vault_ids || []).join(","),
    replay_enabled: connection?.config.replay_enabled ?? true,
    prompt_evolution_enabled: connection?.config.prompt_evolution_enabled ?? false,
    replay_environment_id: connection?.config.replay_environment_id || "",
    replay_vault_ids: (connection?.config.replay_vault_ids || []).join(","),
    poll_interval_seconds: connection?.config.poll_interval_seconds || 60,
    sync_interval_seconds: connection?.config.sync_interval_seconds || 30,
    user_tag_prefix: connection?.config.user_tag_prefix || "te-user:",
    runtime_binding: JSON.stringify(connection?.config.runtime_binding || {}, null, 2),
    replay_isolation: JSON.stringify(connection?.config.replay_isolation || {}, null, 2),
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [tokenNotice, setTokenNotice] = useState("");
  const tenantId = getActiveTenantId();
  useEffect(() => {
    if (!tenantId || connection) return;
    let cancelled = false;
    getTenantToken(tenantId).then(result => {
      if (cancelled) return;
      if (result.agent_token) {
        setDraft(value => ({ ...value, tenant_token: value.tenant_token || result.agent_token! }));
        setTokenNotice("已填入当前租户 Key，可直接复用。");
      } else {
        setTokenNotice("旧 Key 尚未留存，请填写原 Key；保存后可继续查看和复用。");
      }
    }).catch(() => {
      if (!cancelled) setTokenNotice("未能读取当前租户 Key，可填写原 Key。");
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
      const result = await saveConnection({
        ...draft, expected_revision: connection?.revision || 0,
        ...(!connection && { provider: `${platform}-managed-agents` }),
        vault_ids: list(draft.vault_ids), replay_vault_ids: list(draft.replay_vault_ids),
        runtime_binding: JSON.parse(draft.runtime_binding), replay_isolation: JSON.parse(draft.replay_isolation),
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
  return <Dialog open onOpenChange={open => !open && onClose()}>
    <DialogContent className="max-h-[90vh] overflow-auto sm:max-w-[760px]">
      <DialogHeader><DialogTitle>{connection ? "编辑 MA 连接" : "接入 Managed Agent"}</DialogTitle></DialogHeader>
      <form onSubmit={submit} className="space-y-5">
        <div className="grid gap-3 sm:grid-cols-2">
          {!connection && <ArkPlatformSelect label="MA 平台" value={platform} onChange={p => {
            if (p !== "volcengine" && p !== "byteplus") return;
            setPlatform(p);
            setDraft(v => ({ ...v, ma_base_url: arkBaseUrls[p], ma_api_key: "" }));
          }} />}
          {field("ma_base_url", "MA API 地址")}
          {field("display_name", "连接名称")}{field("default_user_id", "默认归属用户 ID（可选）", "text", false)}
          {field("entry_agent_id", "入口 Agent ID")}{field("environment_id", "业务 Environment ID", "text", false)}
          {field("ma_api_key", connection ? "MA Key（留空保留）" : "MA Key", "password", !connection)}
          {field("tenant_token", connection ? "租户 Key（留空保留）" : "当前租户 Key（tevt_）", "text", !connection)}
        </div>
        {tokenNotice && <p className="text-xs text-muted-foreground">{tokenNotice}</p>}
        <p className="text-xs text-muted-foreground">业务环境自动从该 Agent 的最新业务会话识别并更新。Environment ID 可留空；尚无会话时可填写初始环境。</p>
        <p className="text-xs text-muted-foreground">原会话缺少提交人信息时，默认归属留空会显示“未知提交人”。仅在确认归属时填写。</p>
        <p className="text-xs text-muted-foreground">租户 Key 可在“成员与接入”查看、复制。已有会话保持其固定版本，新会话使用完整应用的发布版本。</p>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={draft.replay_enabled}
            onChange={e => setDraft(v => ({ ...v, replay_enabled: e.target.checked }))} />启用隔离 MA True Replay
        </label>
        {draft.replay_enabled && <ReplayResources connection={connection} />}
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={draft.prompt_evolution_enabled}
            onChange={e => setDraft(v => ({ ...v, prompt_evolution_enabled: e.target.checked }))} />
          为此连接启用 Prompt 进化和 Skill 的 Prompt 上下文
        </label>
        <details className="rounded-lg border p-3">
          <summary className="cursor-pointer text-sm font-semibold">连接、归属与运行时配置</summary>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            {field("team_evolver_url", "本系统 pull 地址")}
            {field("vault_ids", "业务 Vault ID（逗号分隔）", "text", false)}
            {field("user_tag_prefix", "用户标签前缀")}
            {(["poll_interval_seconds", "sync_interval_seconds"] as const).map((key, index) =>
              <label key={key} className="text-xs">{index ? "同步间隔（秒）" : "采集间隔（秒）"}
                <Input type="number" min={15} max={86400} value={draft[key]} className="mt-1"
                  onChange={e => setDraft(v => ({ ...v, [key]: Number(e.target.value) }))} /></label>)}
          </div>
          {(["runtime_binding", "replay_isolation"] as const).map(key =>
            <label key={key} className="mt-3 block text-xs">{key === "runtime_binding" ? "运行时绑定 JSON" : "回放隔离能力 JSON"}
              <Textarea className="mt-1 font-mono text-xs" rows={4} value={draft[key]}
                onChange={e => setDraft(v => ({ ...v, [key]: e.target.value }))} /></label>)}
        </details>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <div className="flex justify-end gap-2"><Button type="button" variant="outline" onClick={onClose}>取消</Button>
          <Button disabled={busy} type="submit">{busy ? "保存中…" : connection ? "保存配置" : "保存并发现资源"}</Button></div>
      </form>
    </DialogContent>
  </Dialog>;
}
