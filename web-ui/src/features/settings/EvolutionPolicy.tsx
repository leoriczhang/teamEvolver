import { useEffect, useState } from "react";
import { api } from "@/api/client";
import { Panel, Pill } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import EvolutionBatch from "@/features/skills/EvolutionBatch";
import type { EvolveProcessSettings } from "@/features/skills/api/client";

const path = "/api/skill-evolution/settings";
const limits = [
  { name: "evolution_interval_seconds", label: "自动进化间隔（秒）", fallback: 600, min: 60, max: 604800 },
  { name: "min_group_sessions", label: "最少独立会话数", fallback: 2, min: 1, max: 100 },
  { name: "min_group_users", label: "最少不同用户数", fallback: 2, min: 1, max: 100 },
  { name: "evolution_max_sessions", label: "每轮会话上限", fallback: 100, min: 1, max: 200 },
  { name: "experience_interval_seconds", label: "独立经验提炼间隔（秒）", fallback: 120, min: 30, max: 604800 },
] as const;

export default function EvolutionPolicy({ section = "run" }: { section?: "run" | "validation" | "onboarding" }) {
  const [saved, setSaved] = useState<EvolveProcessSettings>();
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  const revision = saved?.revision;
  const automatic = saved?.evolve?.evolution_trigger_mode === "automatic";
  const field = (key: string, fallback: string | number, group: "evolve" | "validation" = "evolve") =>
    draft[key] ?? String(saved?.[group]?.[key] ?? fallback);
  const change = (key: string, value: string) => {
    setDraft(previous => ({ ...previous, [key]: value }));
    setNotice("");
  };

  useEffect(() => {
    const controller = new AbortController();
    api<EvolveProcessSettings>(path, { signal: controller.signal }).then(
      value => { if (!controller.signal.aborted) setSaved(value); },
      reason => { if (!controller.signal.aborted) setError(reason.message || "无法读取进化策略"); },
    );
    return () => controller.abort();
  }, [reload]);

  async function save(enable = false) {
    if (typeof revision !== "number" || busy) return;
    const values = enable ? { evolution_trigger_mode: "automatic" } : draft;
    const patch = Object.fromEntries(Object.entries(values).flatMap(([key, value]) => {
      const group = section === "validation" ? "validation" : "evolve";
      const next = key === "auto_evaluate" ? value === "true" :
        limits.some(item => item.name === key) ? Number(value) : value;
      return saved?.[group]?.[key] === next ? [] : [[key, next]];
    }));
    if (!Object.keys(patch).length) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const value = await api<EvolveProcessSettings>(path, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision, [section === "validation" ? "validation" : "evolve"]: patch }),
      });
      setSaved(value);
      setDraft({});
      setNotice("已保存");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "保存失败");
    } finally { setBusy(false); }
  }

  const retry = () => {
    setError(""); setNotice(""); setSaved(undefined); setDraft({}); setReload(value => value + 1);
  };
  const unavailable = typeof revision !== "number";
  const status = <>
    {error && <div className="flex flex-wrap items-center gap-2 text-sm text-destructive" role="alert">
      <span>{error}</span><Button size="sm" variant="outline" type="button" disabled={busy} onClick={retry}>重新读取策略</Button>
    </div>}
    {!saved && !error && <p role="status" className="text-sm text-muted-foreground">正在读取当前租户策略…</p>}
    {notice && <p role="status" className="text-sm text-muted-foreground">{notice}</p>}
  </>;

  if (section === "onboarding") return <div className="space-y-2">
    <p className="text-sm text-muted-foreground">此开关作用于当前租户。开启后，符合现有策略的会话会进入进化；不会改动验证或发布策略。</p>
    {status}
    {saved && <div className="flex items-center gap-3">
      <Pill tone={automatic ? "green" : "gray"}>{automatic ? "自动进化已开启" : "当前仅手动触发"}</Pill>
      {!automatic && <Button size="sm" disabled={busy || unavailable} onClick={() => void save(true)}>
        {busy ? "开启中…" : "开启自动进化"}
      </Button>}
    </div>}
  </div>;

  const run = section === "run";
  return <div className={run ? "mx-auto max-w-[1100px] space-y-5 p-5" : ""}>
    <Panel title={run ? "自动进化与会话门槛" : "验证与发布策略"}>
      <form className="space-y-4 p-4" onSubmit={event => { event.preventDefault(); void save(); }}>
        {status}
        {saved && <fieldset disabled={busy || unavailable} className="grid gap-4 sm:grid-cols-2">
          {run ? <>
            <label className="flex min-w-0 items-center justify-between gap-3 rounded-lg border border-accent p-4 sm:col-span-2">
              <span><strong className="block text-sm">自动 Skill 进化</strong>
                <span className="text-xs text-muted-foreground">有符合条件的会话时按设定间隔触发。</span></span>
              <input type="checkbox" aria-label="自动 Skill 进化"
                checked={field("evolution_trigger_mode", "manual") === "automatic"}
                onChange={event => change("evolution_trigger_mode", event.target.checked ? "automatic" : "manual")} />
            </label>
            <label className="text-sm">经验提炼触发方式
              <select className="mt-1 block h-9 w-full rounded-md border bg-background px-2"
                value={field("experience_trigger_mode", "inherit")} onChange={event => change("experience_trigger_mode", event.target.value)}>
                <option value="inherit">跟随自动进化</option>
                <option value="manual">仅手动提炼</option>
                <option value="automatic">独立定时提炼</option>
              </select>
            </label>
            {limits.map(item => <label className="text-sm" key={item.name}>{item.label}
              <Input className="mt-1" type="number" min={item.min} max={item.max} required
                value={field(item.name, item.fallback)} onChange={event => change(item.name, event.target.value)} />
            </label>)}
          </> : <>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={field("auto_evaluate", "false", "validation") === "true"}
                onChange={event => change("auto_evaluate", String(event.target.checked))} />自动提交验证
            </label>
            <label className="text-sm">验证通过后
              <select className="mt-1 block h-9 w-full rounded-md border bg-background px-2"
                value={field("publish_mode", "manual", "validation")} onChange={event => change("publish_mode", event.target.value)}>
                <option value="manual">人工审核发布</option>
                <option value="automatic">自动发布</option>
              </select>
            </label>
          </>}
        </fieldset>}
        {saved && <Button type="submit" disabled={busy || unavailable || !Object.keys(draft).length}>
          {busy ? "保存中…" : run ? "保存运行策略" : "保存验证与发布策略"}
        </Button>}
      </form>
    </Panel>
    {run && saved && <EvolutionBatch active revision={revision ?? 0} />}
  </div>;
}
