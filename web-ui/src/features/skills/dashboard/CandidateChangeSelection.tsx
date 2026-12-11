import { api } from "@/api/client";
import UnifiedDiffView from "@/components/UnifiedDiffView";
import { Button } from "@/components/ui/button";
import { useState } from "react";
import type { BundleDiff, Candidate, CandidateChangeGroup } from "../api/client";
import { readableExperienceLinks } from "../experiencePaths";

function ChangeDiff({ diff }: { diff: BundleDiff }) {
  return <div className="space-y-2">
    {(diff.files ?? []).filter(file => file.status !== "unchanged").map(file =>
      <div key={file.path} className="text-xs">
        <p className="mb-1 font-mono break-all">{file.path} · {
          file.status === "added" ? "新增" : file.status === "deleted" ? "删除" : "修改"
        }</p>
        {file.diff ? <UnifiedDiffView
          diff={/\.m(?:d|arkdown|dx)$/i.test(file.path) ? readableExperienceLinks(file.diff) : file.diff}
          className="max-h-[280px]"
        /> : <p className="text-muted-foreground">文件内容有变化，无可显示的文本差异。</p>}
      </div>
    )}
  </div>;
}

export default function CandidateChangeSelection({
  jobId, revision, groups, disabled, onDirtyChange, onApplied,
}: {
  jobId: string;
  revision: number;
  groups: CandidateChangeGroup[];
  disabled: boolean;
  onDirtyChange: (dirty: boolean) => void;
  onApplied: (detail: Candidate) => void;
}) {
  const [selected, setSelected] = useState(() => groups.map(group => group.id));
  const [preview, setPreview] = useState<BundleDiff | null>(null);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const dirty = selected.length !== groups.length;
  const url = `/api/skill-candidates/${encodeURIComponent(jobId)}/changes`;

  function changeSelection(ids: string[]) {
    setSelected(ids);
    setPreview(null);
    setError("");
    onDirtyChange(ids.length !== groups.length);
  }

  async function submit(apply: boolean) {
    if (working || disabled || !dirty || !selected.length || (apply && !preview?.after_tree_sha256)) return;
    setWorking(true);
    setError("");
    try {
      const body = { candidate_revision: revision, selected_change_ids: selected };
      if (apply) {
        const detail = await api<Candidate>(url, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...body, preview_tree_sha256: preview?.after_tree_sha256 }),
        });
        onApplied(detail);
      } else {
        const result = await api<{ bundle_diff: BundleDiff }>(`${url}/preview`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        setPreview(result.bundle_diff);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "处理所选改动失败");
    } finally {
      setWorking(false);
    }
  }

  return <fieldset className="mb-4 space-y-2 rounded-lg border border-border p-3" disabled={disabled || working}>
    <legend className="px-1 text-sm font-semibold">选择要采纳的改动</legend>
    <p className="text-xs text-muted-foreground">已选 {selected.length} / {groups.length} 项。配套文件会随所属改动一起采纳。</p>
    {groups.map(group => <div key={group.id} className="rounded-md border border-border p-2">
      <label className="flex items-start gap-2 text-sm font-medium">
        <input type="checkbox" className="mt-1" checked={selected.includes(group.id)} onChange={event => {
          changeSelection(event.target.checked ? [...selected, group.id] : selected.filter(id => id !== group.id));
        }} />
        {group.title}
      </label>
      {group.reason && <p className="ml-5 text-xs text-muted-foreground">{group.reason}</p>}
      <details className="ml-5 mt-1 text-xs">
        <summary className="cursor-pointer">查看 {group.paths.length} 个文件的差异</summary>
        <div className="mt-2"><ChangeDiff diff={group.diff} /></div>
      </details>
    </div>)}
    {dirty && <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" variant="outline" disabled={disabled || working || !selected.length} onClick={() => void submit(false)}>
        预览所选改动
      </Button>
      <Button size="sm" variant="ghost" disabled={disabled || working} onClick={() => changeSelection(groups.map(group => group.id))}>
        取消选择
      </Button>
      {!selected.length && <span className="text-xs text-muted-foreground">至少保留一项改动；全部不采纳可驳回候选。</span>}
    </div>}
    {preview && <div className="space-y-2 rounded-md bg-surface-subtle p-3">
      <p className="text-sm font-semibold">所选改动合并预览</p>
      <ChangeDiff diff={preview} />
      <p className="text-xs text-muted-foreground">应用后会保存为候选的新修订，清除旧验证结果，正式 Skill 不会变化。</p>
      <Button size="sm" disabled={disabled || working} onClick={() => void submit(true)}>应用所选改动</Button>
    </div>}
    {working && <p role="status" className="text-xs text-muted-foreground">正在处理所选改动…</p>}
    {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
  </fieldset>;
}
