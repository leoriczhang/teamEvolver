import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { Pill } from "@/components/common";
import { api, caseViewPath, jsonBody, type CaseSummary } from "@/features/replay/api/datasets";
import DatasetCaseInputs from "@/features/replay/datasets/DatasetCaseInputs";
import { toastErr, toastOk } from "@/lib/toast";
import { useEffect, useState } from "react";

const message = (error: unknown) => error instanceof Error ? error.message : "请稍后重试。";

type DialogProps = { path: string; readOnly: boolean; onClose: () => void; onSaved: () => void };

export default function DatasetCaseDialog({ path, readOnly, onClose, onSaved }: DialogProps) {
  const [summary, setSummary] = useState<CaseSummary | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    void api<CaseSummary>(caseViewPath(path, "summary"), { signal: controller.signal }).then(
      value => { if (!controller.signal.aborted) setSummary(value); },
      err => { if (!controller.signal.aborted) setError(message(err)); },
    );
    return () => controller.abort();
  }, [path, attempt]);

  return <Dialog open onOpenChange={open => !open && onClose()}>
    <DialogContent className="sm:max-w-[850px] max-h-[90vh] overflow-y-auto">
      <DialogTitle>Session 与重回放条件</DialogTitle>
      <DialogDescription>{summary
        ? `来源 ${summary.provenance.trace_id || summary.provenance.session_id || "—"}。Checklist 可按每行一条细化。`
        : "查看初始 Query、附件、原始对话和 Checklist。"}</DialogDescription>
      {summary ? <CaseFields datasetCase={summary} path={path} readOnly={readOnly} onClose={onClose} onSaved={onSaved} />
        : error ? <div className="flex flex-wrap items-center gap-2">
          <p role="alert" className="text-sm text-destructive">加载用例失败：{error}</p>
          <Button variant="outline" size="sm" onClick={() => { setError(""); setAttempt(value => value + 1); }}>重试</Button>
        </div> : <p role="status" className="text-sm text-muted-foreground">正在加载用例…</p>}
    </DialogContent>
  </Dialog>;
}

function CaseFields({ datasetCase, path, readOnly, onClose, onSaved }: DialogProps & { datasetCase: CaseSummary }) {
  const [query, setQuery] = useState(datasetCase.query);
  const [outputChecks, setOutputChecks] = useState(datasetCase.checks.filter(check => check.kind === "output").map(check => check.text).join("\n"));
  const [trajectoryChecks, setTrajectoryChecks] = useState(datasetCase.checks.filter(check => check.kind === "trajectory").map(check => check.text).join("\n"));
  const [busy, setBusy] = useState(false);
  const evidenceLabels = { text: "回复", artifact: "交付文件", image: "画面", video: "连续画面", audio: "音频", audio_video: "音画对照" };
  async function save() {
    setBusy(true);
    const output = outputChecks.split("\n").map(text => text.trim()).filter(Boolean);
    const trajectory = trajectoryChecks.split("\n").map(text => text.trim()).filter(Boolean);
    const occupied = new Set(datasetCase.checks.map(item => item.id));
    const preserve = (kind: "output" | "trajectory", texts: string[]) => {
      const prior = datasetCase.checks.filter(item => item.kind === kind);
      const unchanged = new Set(texts);
      const used = new Set<string>();
      return texts.map((text, index) => {
        const current = prior.find(item => item.text === text && !used.has(item.id));
        const edited = prior.length === texts.length && !unchanged.has(prior[index].text) && !used.has(prior[index].id)
          ? prior[index] : null;
        const check = current || edited;
        if (check) { used.add(check.id); return { ...check, text }; }
        let id = `${kind === "output" ? "R" : "T"}${index + 1}`;
        while (occupied.has(id)) id += "_";
        occupied.add(id);
        return { id, kind, text };
      });
    };
    const checks = [...preserve("output", output), ...preserve("trajectory", trajectory)];
    try { await api(path, jsonBody({ query, checks, expected_revision: datasetCase.dataset_revision }, "PATCH")); toastOk("重回放 Case 已更新"); onSaved(); }
    catch (err) { toastErr("保存失败", message(err)); }
    finally { setBusy(false); }
  }
  return <>
    <label className="space-y-2">初始 Query<Textarea aria-label="初始 Query" className="min-h-[120px]" disabled={readOnly} value={query} onChange={e => setQuery(e.target.value)} /></label>
    <DatasetCaseInputs path={path} summary={datasetCase} />
    <label className="space-y-2">输出 Checklist（每行一条）<Textarea aria-label="输出 Checklist" className="min-h-[140px]" disabled={readOnly} value={outputChecks} onChange={e => setOutputChecks(e.target.value)} /></label>
    <label className="space-y-2">轨迹 Checklist（每行一条）<Textarea aria-label="轨迹 Checklist" className="min-h-[120px]" disabled={readOnly} value={trajectoryChecks} onChange={e => setTrajectoryChecks(e.target.value)} /></label>
    {datasetCase.checks.some(check => check.evidence_mode) && <details className="rounded-lg border p-3">
      <summary className="cursor-pointer font-semibold">逐项核验方式</summary>
      <ul className="mt-2 space-y-2 text-sm">{datasetCase.checks.map(check => check.evidence_mode &&
        <li key={check.id}><Pill tone="blue">{evidenceLabels[check.evidence_mode]}</Pill> {check.text}</li>)}</ul>
    </details>}

    <div className="flex justify-end gap-2"><Button variant="outline" onClick={onClose}>关闭</Button><Button disabled={readOnly || busy || !query.trim() || !(outputChecks.trim() || trajectoryChecks.trim())} onClick={save}>{readOnly ? "只读" : busy ? "保存中…" : "保存条件"}</Button></div>
  </>;
}
