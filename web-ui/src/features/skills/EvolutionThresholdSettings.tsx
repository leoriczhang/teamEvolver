import { api } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { type EvolveProcessSettings } from "@/features/skills/api/client";
import { SlidersHorizontal } from "lucide-react";
import { useEffect, useState } from "react";

const path = "/api/skill-evolution/settings";
const fields = [
  { key: "min_group_sessions", label: "最少独立会话数" },
  { key: "min_group_users", label: "最少不同用户数" },
] as const;
type Draft = [string, string];
const readDraft = (settings: EvolveProcessSettings): Draft => [
  String(settings.evolve.min_group_sessions), String(settings.evolve.min_group_users),
];

export default function EvolutionThresholdSettings({ active }: { active: boolean }) {
  const [saved, setSaved] = useState<EvolveProcessSettings | null>(null);
  const [draft, setDraft] = useState<Draft>(["", ""]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!active) return;
    let current = true;
    setError("");
    setNotice("");
    setSaved(null);
    api<EvolveProcessSettings>(path).then(row => {
      if (!current) return;
      setSaved(row);
      setDraft(readDraft(row));
    }).catch(e => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [active, attempt]);

  const valid = draft.every(value => /^\d+$/.test(value) && Number(value) >= 1 && Number(value) <= 100);
  const dirty = saved && draft.some((value, i) => value !== readDraft(saved)[i]);

  async function save() {
    if (!saved || !dirty || !valid || busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const row = await api<EvolveProcessSettings>(path, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          revision: saved.revision,
          evolve: { min_group_sessions: Number(draft[0]), min_group_users: Number(draft[1]) },
        }),
      });
      setSaved(row);
      setDraft(readDraft(row));
      setNotice("门槛已保存，将用于新受理的进化周期。");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return <form className="mb-5 rounded-xl border border-border bg-surface p-4"
    onSubmit={e => { e.preventDefault(); void save(); }}>
    <div className="mb-3 flex items-baseline gap-2">
      <SlidersHorizontal className="size-4 self-center text-accent" aria-hidden />
      <h2 className="text-sm font-semibold">进化证据门槛</h2>
      <span className="text-xs text-muted-foreground">当前租户</span>
    </div>
    <p className="mb-3 text-xs leading-relaxed text-muted-foreground">
      周期判定和模型提示词共用这两个值。会话拆分只算一次，身份未知的会话不计入用户数。
    </p>
    {saved ? <div className="flex flex-wrap items-end gap-3">
      {fields.map(({ key, label }, i) => <label key={key} className="grid w-40 gap-1 text-xs font-semibold">
        {label}
        <Input type="number" inputMode="numeric" min={1} max={100} step={1} required disabled={busy}
          value={draft[i]} onChange={e => {
            const value = e.target.value;
            setNotice("");
            setDraft(previous => i === 0 ? [value, previous[1]] : [previous[0], value]);
          }} />
      </label>)}
      <Button type="submit" size="sm" disabled={!dirty || !valid || busy}>{busy ? "保存中…" : "保存门槛"}</Button>
      {!valid && <p className="text-xs text-destructive">请输入 1–100 的整数。</p>}
    </div> : !error && <p className="text-xs text-muted-foreground">正在读取当前门槛…</p>}
    {notice && <p role="status" className="mt-3 text-xs text-muted-foreground">{notice}</p>}
    {error && <div className="mt-2 flex flex-wrap items-center gap-2">
      <p role="alert" className="text-xs text-destructive">{error}</p>
      <Button size="sm" type="button" variant="outline" onClick={() => setAttempt(n => n + 1)}>重新读取</Button>
    </div>}
  </form>;
}
