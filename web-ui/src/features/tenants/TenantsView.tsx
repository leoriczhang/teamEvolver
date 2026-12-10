import { Empty,Panel,Pill,StatCard } from "@/components/common";
import { Button } from "@/components/ui/button";
import {
Dialog,
DialogContent,
DialogFooter,
DialogHeader,
DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { type UserProfile } from "@/features/admin/api/client";
import { createTenant,getTenantConfig,getTenantRuntimeConfig,listTenants,rotateTenantToken,setTenantStatus,updateTenantConfig,updateTenantRuntimeConfig,type TenantInfo,type TenantsResp,type TenantRuntimeResp } from "@/features/tenants/api/client";
import { RuntimeCapacityFields,validRuntimeCapacity } from "./RuntimeCapacityFields";
import { toastErr,toastOk } from "@/lib/toast";
import { cn } from "@/lib/utils";
import { Check,Copy,KeyRound,Plus,RefreshCw,Settings2 } from "lucide-react";
import { useCallback,useEffect,useRef,useState } from "react";

// Show the tenant credential with a copy action; it remains available in Members & Access.
function TokenReveal({
  label,
  token,
  onDismiss,
}: {
  label: string;
  token: string;
  onDismiss: () => void;
}) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="rounded-[12px] border border-amber-300 bg-amber-50 p-4">
      <div className="text-[13px] font-bold text-amber-900">{label}</div>
      <div className="mt-1 text-[11px] leading-relaxed text-amber-800">
        该 Key 可在「会话接入 → Runtime 主动上报」重复查看、复制，接入 Agent 时直接复用。它是本租户的机器凭证，用于
        Agent 侧 <span className="mono"> Authorization: Bearer </span> 接入：Session 上报、Skill 拉取与
        Context Workspace；请求中需声明
        <span className="mono"> user_id </span>，Account 由租户配置确定。
      </div>
      <div className="mt-3 flex items-center gap-2">
        <code className="mono min-w-0 flex-1 break-all rounded-lg border border-amber-300/70 bg-white/80 px-3 py-2 text-[12px]">
          {token}
        </code>
        <Button
          size="sm"
          variant="outline"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(token);
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            } catch {
              toastErr("复制失败", "请手动选择复制");
            }
          }}
        >
          {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
          {copied ? "已复制" : "复制"}
        </Button>
      </div>
      <div className="mt-3 text-right">
        <Button size="sm" variant="outline" onClick={onDismiss}>
          我已保存，关闭
        </Button>
      </div>
    </div>
  );
}

// Tenant governance owns lifecycle and quotas.
function TenantSettingsDialog({
  tenant,
  onClose,
}: {
  tenant: TenantInfo;
  onClose: () => void;
}) {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [maxConcurrentSessions, setMaxConcurrentSessions] = useState("");
  const [maxEvolvePerDay, setMaxEvolvePerDay] = useState("");
  const [runtime, setRuntime] = useState<TenantRuntimeResp | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      try {
        const [data, execution] = await Promise.all([
          getTenantConfig(tenant.tenant_id), getTenantRuntimeConfig(tenant.tenant_id),
        ]);
        if (cancelled) return;
        setRuntime(execution);
        const ov = data.config_overrides || {};
        const concurrent = Number(ov.max_concurrent_sessions);
        const daily = Number(ov.max_evolve_per_day);
        setMaxConcurrentSessions(Number.isFinite(concurrent) && concurrent > 0 ? String(concurrent) : "");
        setMaxEvolvePerDay(Number.isFinite(daily) && daily > 0 ? String(daily) : "");
      } catch (e: any) {
        toastErr("加载租户配置失败", e.message);
        onClose();
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tenant.tenant_id]);

  async function handleSave() {
    const parseQuota = (raw: string, label: string): number | null => {
      if (!raw.trim() || Number(raw) === 0) return null;
      const value = Number(raw);
      if (!Number.isInteger(value) || value < 1) {
        throw new Error(`${label}必须是正整数，留空或填 0 表示不限制`);
      }
      return value;
    };
    let overrides: Record<string, number | null>;
    try {
      overrides = {
        max_concurrent_sessions: parseQuota(maxConcurrentSessions, "并发 Session 上限"),
        max_evolve_per_day: parseQuota(maxEvolvePerDay, "每日 Evolution 上限"),
      };
    } catch (e: any) {
      toastErr("配额格式不正确", e.message);
      return;
    }
    if (!runtime || !validRuntimeCapacity(runtime.config)) {
      toastErr("执行限制格式不正确", "可留空或填正整数；两项均设置时，模型队列容量须不小于模型并发。");
      return;
    }
    setSaving(true);
    try {
      setRuntime(await updateTenantRuntimeConfig(tenant.tenant_id, runtime));
      await updateTenantConfig(tenant.tenant_id, overrides);
      toastOk("租户配置已保存", `${tenant.display_name} · 独立执行容量约 5 秒内生效`);
      onClose();
    } catch (e: any) {
      toastErr("保存租户配置失败", e.message);
    } finally {
      setSaving(false);
    }
  }

  function label(text: string) {
    return <span className="mb-1.5 block text-xs font-semibold text-muted-foreground">{text}</span>;
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="max-h-[85vh] max-w-[840px] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>
            租户设置 · {tenant.display_name}
            <span className="mono ml-2 text-xs font-normal text-muted-foreground">{tenant.tenant_id}</span>
          </DialogTitle>
        </DialogHeader>
        {loading ? (
          <div className="py-8 text-center text-sm text-muted-foreground">加载配置中…</div>
        ) : (
          <div className="space-y-5">
            {runtime && <RuntimeCapacityFields value={runtime.config}
              onChange={(value) => setRuntime({ ...runtime, config: value })} />}
            <section>
              <div className="mb-1 text-[13px] font-bold">运行配额</div>
              <p className="mb-3 text-xs text-muted-foreground">留空或填 0 表示不限制。</p>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block">
                  {label("并发 Session 上限")}
                  <Input
                    type="number"
                    min="0"
                    step="1"
                    value={maxConcurrentSessions}
                    placeholder="不限制"
                    onChange={(e) => setMaxConcurrentSessions(e.target.value)}
                  />
                </label>
                <label className="block">
                  {label("每日 Evolution 上限")}
                  <Input
                    type="number"
                    min="0"
                    step="1"
                    value={maxEvolvePerDay}
                    placeholder="不限制"
                    onChange={(e) => setMaxEvolvePerDay(e.target.value)}
                  />
                </label>
              </div>
            </section>
          </div>
        )}
        <DialogFooter>
          <Button variant="outline" size="sm" onClick={onClose} disabled={saving}>
            取消
          </Button>
          <Button size="sm" onClick={handleSave} disabled={loading || saving}>
            {saving ? "保存中…" : "保存设置"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default function TenantsView({
  active,
  user,
}: {
  active: boolean;
  user?: UserProfile | null;
}) {
  const [resp, setResp] = useState<TenantsResp | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [accountId, setAccountId] = useState("");
  const [creating, setCreating] = useState(false);
  const [busyTenantId, setBusyTenantId] = useState("");
  // (tenant_id, label, token) — the latest one-shot token reveal.
  const [reveal, setReveal] = useState<{ tenantId: string; label: string; token: string } | null>(null);
  // Tenant whose config editor is open.
  const [configTenant, setConfigTenant] = useState<TenantInfo | null>(null);
  const loaded = useRef(false);

  const isAdmin = user?.platform_role === "platform_admin";
  const canManage = (tenantId: string) => user?.tenant_id === tenantId && user?.role === "admin";

  const refresh = useCallback(async (notify = false) => {
    setLoading(true);
    setError("");
    try {
      const data = await listTenants();
      setResp(data);
      if (notify) toastOk("租户列表已刷新");
    } catch (e: any) {
      setError(e.message || String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!active || !isAdmin || loaded.current) return;
    loaded.current = true;
    refresh();
  }, [active, isAdmin, refresh]);

  if (!isAdmin) {
    return (
      <Panel title="租户管理" count="需要管理员权限">
        <Empty>仅平台超级管理员可创建和禁用租户。</Empty>
      </Panel>
    );
  }

  const mode = resp?.mode || "single";
  const tenants = resp?.tenants || [];
  const activeCount = tenants.filter((t) => t.status === "active").length;
  const configured = Boolean(resp?.machine_credential?.configured);
  const envVar = resp?.machine_credential?.env_var || "TEAMEVOLVER_TENANT_TOKEN";
  const prefix = resp?.machine_credential?.prefix || "tevt_";

  async function handleCreate() {
    const name = displayName.trim();
    if (!name) {
      toastErr("创建失败", "请填写租户名称");
      return;
    }
    setCreating(true);
    try {
      const data = await createTenant(name, accountId.trim());
      setDisplayName("");
      setAccountId("");
      setReveal({
        tenantId: data.tenant.tenant_id,
        label: `租户「${data.tenant.display_name}」的机器凭证（全权）`,
        token: data.agent_token,
      });
      const ov = data.openviking_account;
      const ovAction = ov?.action;
      const ovLabel =
        ovAction === "created"
          ? `OpenViking 账号「${ov.account_id}」已创建并绑定`
          : ovAction === "bound"
            ? `OpenViking 账号「${ov.account_id}」已存在，自动绑定`
            : `OpenViking 账号绑定失败${ov?.error ? `：${ov.error}` : "，请手动创建同名账号"}`;
      const ovToast = ovAction === "failed" ? toastErr : toastOk;
      ovToast(ovAction === "failed" ? "账号绑定失败" : "账号已绑定", ovLabel);
      toastOk("租户已创建", data.tenant.display_name);
      await refresh();
    } catch (e: any) {
      toastErr("创建失败", e.message);
    } finally {
      setCreating(false);
    }
  }

  async function handleRotate(tenant: TenantInfo) {
    if (
      !window.confirm(
        `确定轮换租户「${tenant.display_name}」的机器凭证？旧 token 立即失效，使用它的 Agent 将无法再上报数据或读取 Context。`
      )
    ) {
      return;
    }
    setBusyTenantId(tenant.tenant_id);
    try {
      const data = await rotateTenantToken(tenant.tenant_id);
      setReveal({
        tenantId: tenant.tenant_id,
        label: `租户「${tenant.display_name}」的新机器凭证（全权）`,
        token: data.agent_token,
      });
      toastOk("token 已轮换", tenant.display_name);
    } catch (e: any) {
      toastErr("轮换失败", e.message);
    } finally {
      setBusyTenantId("");
    }
  }

  async function handleToggleStatus(tenant: TenantInfo) {
    const next = tenant.status === "active" ? "disabled" : "active";
    if (
      next === "disabled" &&
      !window.confirm(
        `确定禁用租户「${tenant.display_name}」？其 agent token 将立即停止鉴权，调度器也不再为它运行进化周期。`
      )
    ) {
      return;
    }
    setBusyTenantId(tenant.tenant_id);
    try {
      await setTenantStatus(tenant.tenant_id, next);
      toastOk(next === "active" ? "租户已启用" : "租户已禁用", tenant.display_name);
      await refresh();
    } catch (e: any) {
      toastErr("状态变更失败", e.message);
    } finally {
      setBusyTenantId("");
    }
  }

  return (
    <div className="space-y-4">
      {mode === "single" && (
        <div className="rounded-[14px] border border-border bg-surface p-4 text-[12px] leading-relaxed text-muted-foreground shadow-[var(--shadow-soft)]">
          当前为<b className="text-foreground">单租户兼容模式</b>（<span className="mono">storage_pg</span>
          未启用）：只有 default 一个租户，创建/禁用/轮换等管理操作不可用。接入凭证为
          <span className="mono"> {envVar} </span>
          配置的全权机器凭证：
          {configured ? (
            <b className="text-foreground"> 已配置</b>
          ) : (
            <>
              <b className="text-foreground"> 未配置</b>，请生成后写入环境变量并重启：
              <code className="mono mt-1 block break-all rounded bg-muted px-2 py-1 text-[11px]">
                {envVar}=&quot;{prefix}$(python3 -c &apos;import secrets;print(secrets.token_urlsafe(32))&apos;)&quot;
              </code>
            </>
          )}
          开启 PostgreSQL 后端后此页自动切换为多租户管理。
        </div>
      )}

      {reveal && (
        <TokenReveal
          label={reveal.label}
          token={reveal.token}
          onDismiss={() => setReveal(null)}
        />
      )}

      <div className="grid gap-3 sm:grid-cols-3">
        <StatCard label="运行模式" value={mode === "postgres" ? "多租户 (PG)" : "单租户"} />
        <StatCard label="租户总数" value={tenants.length} />
        <StatCard label="活跃租户" value={activeCount} />
      </div>

      {mode === "postgres" && (
        <Panel
          title="新建项目"
          count="Key 可查看和复用"
          extra={
            <Button size="sm" variant="outline" disabled={creating} onClick={handleCreate}>
              <Plus className="size-3.5" />
              创建
            </Button>
          }
        >
          <div className="flex flex-wrap items-center gap-3 px-[14px] py-3">
            <Input aria-label="Account ID" value={accountId} placeholder="Account ID（可选，留空自动生成）" onChange={e => setAccountId(e.target.value)} className="max-w-[260px]" />
            <Input
              value={displayName}
              placeholder="项目名称"
              onChange={(e) => setDisplayName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") handleCreate();
              }}
              className="max-w-[360px]"
            />
            <span className="text-[11px] text-muted-foreground">
              创建后自动生成 <span className="mono">tevt_</span> 前缀的全权机器凭证，可用于 Session 上报、数据源拉取与 Context Workspace。
            </span>
          </div>
          <div className="px-[14px] pb-3 text-[11px] text-muted-foreground">
            Account ID 即租户标识 <span className="mono">tenant_id</span>，需与 OpenViking 中已存在的同名 account 一一对应（PG 多租户模式下，系统将以此值作为 <span className="mono">X-OpenViking-Account</span> 访问对应工作区）。留空时自动生成 <span className="mono">t_</span> 前缀的随机 ID，此时请确保 OpenViking 侧已有同名账号，否则该租户的 Viking 数据访问会失败。
          </div>
        </Panel>
      )}

      <Panel
        title="租户列表"
        count={`${tenants.length} 个租户`}
        extra={
          <Button size="sm" variant="outline" disabled={loading} onClick={() => refresh(true)}>
            <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
            刷新
          </Button>
        }
      >
        <p className="p-3 text-xs text-muted-foreground">切换到目标租户后，可在「当前租户」管理成员和容量，在「会话接入」查看接入凭证。</p>
        {error ? (
          <Empty>
            加载失败：{error}
            <br />
            （多租户 API 需要 storage_pg 已启用且当前账号为管理员）
          </Empty>
        ) : tenants.length === 0 ? (
          <Empty>暂无租户数据。</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-[12.5px]">
              <thead>
                <tr className="border-b border-line bg-surface-subtle text-left text-[11px] font-[700] text-muted-foreground">
                  <th className="px-[14px] py-2.5">租户</th>
                  <th className="px-[14px] py-2.5">tenant_id</th>
                  <th className="px-[14px] py-2.5">状态</th>
                  <th className="px-[14px] py-2.5 text-right">操作</th>
                </tr>
              </thead>
              <tbody>
                {tenants.map((t) => (
                  <tr key={t.tenant_id} className="border-b border-line/60 last:border-0">
                    <td className="px-[14px] py-2.5 font-semibold">{t.display_name}</td>
                    <td className="mono px-[14px] py-2.5 text-muted-foreground">{t.tenant_id}</td>
                    <td className="px-[14px] py-2.5">
                      <Pill tone={t.status === "active" ? "green" : "gray"}>
                        {t.status === "active" ? "活跃" : "已禁用"}
                      </Pill>
                    </td>
                    <td className="px-[14px] py-2.5 text-right">
                      <div className="flex justify-end gap-2">
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={mode !== "postgres" || !canManage(t.tenant_id)}
                          onClick={() => setConfigTenant(t)}
                          title={
                            canManage(t.tenant_id) ? "设置租户独立执行容量与配额" : "请先切换到该租户"
                          }
                        >
                          <Settings2 className="size-3.5" />
                          设置
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={
                            mode !== "postgres" ||
                            !canManage(t.tenant_id) ||
                            t.tenant_id === "default" ||
                            busyTenantId === t.tenant_id
                          }
                          onClick={() => handleRotate(t)}
                          title={
                            t.tenant_id === "default"
                              ? "default 租户不签发机器凭证"
                              : "轮换全权机器凭证（旧 token 立即失效）"
                          }
                        >
                          <KeyRound className="size-3.5" />
                          轮换 token
                        </Button>
                        <Button
                          size="sm"
                          variant={t.status === "active" ? "outline" : "default"}
                          disabled={mode !== "postgres" || busyTenantId === t.tenant_id}
                          onClick={() => handleToggleStatus(t)}
                        >
                          {t.status === "active" ? "禁用" : "启用"}
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      {configTenant && (
        <TenantSettingsDialog
          tenant={configTenant}
          onClose={() => setConfigTenant(null)}
        />
      )}
    </div>
  );
}
