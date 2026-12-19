import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import type { CandidateRejection } from "@/features/skills/api/client";
import { useState } from "react";

export const REJECTION_LABELS: Record<string, string> = {
  insufficient_evidence: "证据或验证不足",
  unsuitable_approach: "方案或改动范围不合适",
  team_policy: "违反团队约定",
  deferred: "暂不推进",
  other: "其他",
};

export default function CandidateRejectDialog({ name, onClose, onReject }: {
  name: string;
  onClose: () => void;
  onReject: (feedback: CandidateRejection) => Promise<void>;
}) {
  const [category, setCategory] = useState("");
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  return (
    <Dialog open onOpenChange={open => { if (!open && !saving) onClose(); }}>
      <DialogContent showCloseButton={!saving} onEscapeKeyDown={() => { if (!saving) onClose(); }}>
        <DialogHeader>
          <DialogTitle>驳回候选</DialogTitle>
          <DialogDescription className="break-all">
            {name} 的候选与评估会保留在历史中。理由可用于整理后续进化和经验提炼的提示词。
          </DialogDescription>
        </DialogHeader>
        <form className="space-y-4" onSubmit={async event => {
          event.preventDefault();
          if (saving) return;
          setSaving(true);
          setError("");
          try {
            await onReject({ category, reason: reason.trim() });
            onClose();
          } catch (e) {
            setError(e instanceof Error ? e.message : "请稍后重试");
          } finally {
            setSaving(false);
          }
        }}>
          <label className="grid gap-1.5 text-xs font-medium">
            原因分类（选填）
            <select className="h-9 rounded-md border border-border bg-background px-2 text-sm"
              value={category} disabled={saving} onChange={event => setCategory(event.target.value)}>
              <option value="">选择原因</option>
              {Object.entries(REJECTION_LABELS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          <label className="grid gap-1.5 text-xs font-medium">
            驳回说明（选填）
            <Textarea value={reason} disabled={saving} onChange={event => setReason(event.target.value)}
              maxLength={2000} rows={4} placeholder="例如：只有单一客户的证据，暂不适合写成团队通用步骤。" />
          </label>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" disabled={saving} onClick={onClose}>取消</Button>
            <Button type="submit" variant="destructive" disabled={saving}>
              {saving ? "驳回中…" : "确认驳回"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
