import { api } from "@/api/client";
import { Pill } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import type { EvolveProcessSettings } from "@/features/skills/api/client";
import { runSkillCommand } from "@/features/skills/api/skillJobs";
import { useEffect, useRef, useState } from "react";

export const BLACKLIST_STAGE = "evolution_blacklist";
const ENABLED = "evolution_blacklist_enabled";
type Draft = { prompt: string; base_revision: number; source_count: number };

export default function EvolutionBlacklistControls({
  settings, revision, canManage, disabled, onSettings, onDraft,
}: {
  settings: EvolveProcessSettings | null;
  revision: number | undefined;
  canManage: boolean;
  disabled: boolean;
  onSettings: (value: EvolveProcessSettings) => void;
  onDraft: (prompt: string) => void;
}) {
  const [confirm, setConfirm] = useState(false);
  const [saving, setSaving] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  const enabled = settings?.evolve[ENABLED] === true;
  const unavailable = disabled || !revision || saving || generating;
  useEffect(() => () => request.current?.abort(), []);

  async function setEnabled(value: boolean) {
    setSaving(true);
    setError("");
    try {
      onSettings(await api<EvolveProcessSettings>("/api/skill-evolution/settings", {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision, evolve: { [ENABLED]: value } }),
      }));
      setConfirm(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  async function generate() {
    const controller = new AbortController();
    request.current = controller;
    setGenerating(true);
    setDraft(null);
    setError("");
    try {
      setDraft(await runSkillCommand<Draft>("/api/skill-evolution/blacklist/draft", {
        method: "POST", signal: controller.signal, headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ expected_revision: revision }),
      }));
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "生成草稿失败");
    } finally {
      if (!controller.signal.aborted) setGenerating(false);
    }
  }

  return (
    <section className="space-y-3 rounded-lg border border-border bg-surface-subtle p-3" aria-label="进化黑名单功能">
      <div className="flex flex-wrap items-center gap-2">
        <strong className="text-sm">进化黑名单功能</strong>
        <Pill tone={enabled ? "green" : "gray"}>{settings ? enabled ? "已开启" : "已关闭" : "状态未知"}</Pill>
        {canManage && <Button size="sm" variant="outline" disabled={unavailable || !settings}
          onClick={() => enabled ? void setEnabled(false) : setConfirm(true)}>
          {enabled ? "关闭功能" : "启用功能"}
        </Button>}
        {canManage && <Button size="sm" variant="outline" disabled={unavailable} onClick={generate}>
          {generating ? "生成草稿中…" : "从驳回反馈生成草稿"}
        </Button>}
      </div>
      <p className="text-xs text-muted-foreground">开启后，选用的提示词版本会拼入新任务的进化和经验提炼提示词。生成草稿不会更改当前版本。</p>
      {error && !confirm && <p role="alert" className="text-xs text-destructive">{error}</p>}
      {draft && <div className="space-y-2 rounded-md border bg-background p-3">
        <p className="text-xs font-medium">待审草稿 · 参考 {draft.source_count} 条驳回反馈</p>
        <pre className="max-h-52 overflow-auto whitespace-pre-wrap break-words text-xs">{draft.prompt}</pre>
        {draft.base_revision !== revision ? <p className="text-xs text-muted-foreground">配置已更新，请基于当前版本重新生成。</p> :
          <Button size="sm" disabled={unavailable} onClick={() => { onDraft(draft.prompt); setDraft(null); }}>载入编辑区</Button>}
      </div>}
      <Dialog open={confirm} onOpenChange={open => { if (!saving) { setError(""); setConfirm(open); } }}>
        <DialogContent showCloseButton={!saving} onEscapeKeyDown={() => { if (!saving) setConfirm(false); }}>
          <DialogHeader>
            <DialogTitle>确认启用进化黑名单功能</DialogTitle>
            <DialogDescription>选用的黑名单提示词将用于启用后受理的进化和经验提炼任务。</DialogDescription>
          </DialogHeader>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <DialogFooter>
            <Button variant="outline" disabled={saving} onClick={() => setConfirm(false)}>取消</Button>
            <Button disabled={saving || disabled} onClick={() => void setEnabled(true)}>{saving ? "启用中…" : "确认启用"}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  );
}
