import { useEffect, useState, type RefObject } from "react";
import { ExternalLink, type LucideIcon } from "lucide-react";
import { api, ApiError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { caseViewPath, type CaseSummary, type DatasetDetail } from "@/features/replay/api/datasets";
import type { Candidate, SkillDetail } from "@/features/skills/api/client";

export type EntityReference = {
  kind: "skill" | "session" | "candidate" | "dataset" | "case";
  id: string;
  caseId?: string;
  label: string;
  color: string;
  Icon: LucideIcon;
  connectionId: string;
};

type Preview = {
  title?: string;
  facts: [string, string | number | undefined][];
  excerptLabel?: string;
  excerpt?: string;
  maSkill?: { id: string; href: string };
};

type SessionArchive = {
  meta?: { title?: string; num_turns?: number };
  judge?: { rationale?: string };
  source?: string;
  business_time?: string;
  ingested_at?: string;
};

function formatTime(value?: string) {
  if (!value) return;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

async function getPreview(reference: EntityReference, signal: AbortSignal): Promise<Preview> {
  const id = encodeURIComponent(reference.id);
  const headers = reference.kind !== "session" && reference.connectionId
    ? { "X-MA-Connection-Id": reference.connectionId } : undefined;
  const options = { signal, headers };
  switch (reference.kind) {
    case "skill": {
      const item = await api<SkillDetail>(`/api/skills/${id}`, options);
      const maId = item.skill_backend === "managed-agents" ? item.skill_id : undefined;
      const maSkill = maId && /^skill-\d{14}-[a-z0-9]+$/.test(maId) ? {
        id: maId,
        href: `https://console.volcengine.com/ark/region:cn-beijing/managed-agents/skills/${maId}`,
      } : undefined;
      return { title: item.name, facts: [["版本", item.version], ["文件数", item.files?.length]],
        excerptLabel: "SKILL.md", excerpt: item.skill_md || item.body || item.description, maSkill };
    }
    case "session": {
      const item = await api<SessionArchive>(`/api/sessions/${id}`, options);
      return { title: item.meta?.title, facts: [["来源", item.source], ["轮次", item.meta?.num_turns],
        ["业务时间", formatTime(item.business_time)], ["入库时间", formatTime(item.ingested_at)]],
        excerptLabel: "评判理由", excerpt: item.judge?.rationale };
    }
    case "candidate": {
      const item = await api<Candidate>(`/api/skill-candidates/${id}/detail?include_replay=false`, options);
      return { title: item.candidate_skill_name || item.skill_name, facts: [
        ["候选修订", item.candidate_revision], ["基线版本", item.base_version], ["审核状态", item.review_status]],
        excerptLabel: "变更理由", excerpt: item.rationale };
    }
    case "dataset": {
      const item = await api<DatasetDetail>(`/api/datasets/${id}?limit=1`, options);
      return { title: item.name, facts: [["修订版本", item.revision], ["用例数", item.total]],
        excerptLabel: "数据集说明", excerpt: item.description };
    }
    case "case": {
      const item = await api<CaseSummary>(
        caseViewPath(`/api/datasets/${id}/cases/${encodeURIComponent(reference.caseId!)}`, "summary"), options,
      );
      return { title: item.metadata?.title, facts: [["检查项", item.checks?.length], ["来源会话", item.provenance?.session_id]],
        excerptLabel: "回放输入", excerpt: item.query };
    }
  }
}

function errorMessage(error: unknown) {
  const status = error instanceof ApiError ? error.status : undefined;
  if (status === 404) return "当前范围内找不到这条引用。";
  if (status === 401 || status === 403) return "当前账号无法查看这条引用。";
  return "暂时无法加载详情，请重试。";
}

export function EntityReferencePreview({ reference, trigger, onClose }: {
  reference: EntityReference;
  trigger: RefObject<HTMLButtonElement>;
  onClose: () => void;
}) {
  const [result, setResult] = useState<{ data: Preview } | { error: string } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const { Icon, color, label, id, caseId } = reference;
  const data = result && "data" in result ? result.data : null;
  const excerpt = data?.excerpt;
  const excerptLimit = 3500;
  const facts = data?.facts.filter(([, value]) => value != null && value !== "");

  useEffect(() => {
    const controller = new AbortController();
    void getPreview(reference, controller.signal).then(
      data => { if (!controller.signal.aborted) setResult({ data }); },
      error => { if (!controller.signal.aborted) setResult({ error: errorMessage(error) }); },
    );
    return () => controller.abort();
  }, [reference, attempt]);

  return (
    <Dialog open onOpenChange={open => { if (!open) onClose(); }}>
      <DialogContent showCloseButton={false} className="max-h-[min(75vh,600px)] overflow-y-auto sm:max-w-[500px]"
        onClick={event => event.stopPropagation()} onEscapeKeyDown={onClose}
        onCloseAutoFocus={event => { event.preventDefault(); trigger.current?.focus(); }}>
        <DialogHeader className="pr-14">
          <span className={`flex w-fit items-center gap-1.5 rounded-md px-2 py-1 text-xs font-semibold ${color.split(" hover:")[0]}`}>
            <Icon aria-hidden="true" className="size-3.5" />{label}
          </span>
          <DialogTitle className="break-all">{data?.title || caseId || id}</DialogTitle>
          <DialogDescription className="break-all font-mono text-xs">{caseId ? `${id} / ${caseId}` : id}</DialogDescription>
        </DialogHeader>
        <Button type="button" size="sm" variant="ghost" className="absolute right-3 top-3" onClick={onClose}>关闭</Button>
        {data?.maSkill && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line px-3 py-2">
            <span className="min-w-0 break-all font-mono text-xs text-muted-foreground">{data.maSkill.id}</span>
            <Button asChild size="sm" variant="outline">
              <a href={data.maSkill.href} target="_blank" rel="noopener noreferrer">
                在 MA 打开 Skill <ExternalLink aria-hidden="true" className="size-3.5" />
              </a>
            </Button>
          </div>
        )}
        {!result && <p role="status" className="border-t border-line pt-3 text-muted-foreground">正在加载详情…</p>}
        {result && "error" in result && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line p-3">
            <p role="alert" className="text-muted-foreground">{result.error}</p>
            <Button type="button" size="sm" variant="outline" onClick={() => { setResult(null); setAttempt(n => n + 1); }}>重试</Button>
          </div>
        )}
        {!!facts?.length && (
          <dl className="grid grid-cols-2 gap-x-4 gap-y-3 rounded-lg border border-line px-3 py-2.5">
            {facts.map(([key, value]) => <div key={key} className="min-w-0">
              <dt className="text-xs text-muted-foreground">{key}</dt>
              <dd className="mt-0.5 break-words font-medium">{value}</dd>
            </div>)}
          </dl>
        )}
        {excerpt && <div>
          <div className="mb-1.5 text-xs font-semibold text-muted-foreground">{data?.excerptLabel}</div>
          <div className={`max-h-60 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-muted p-3 text-xs leading-relaxed ${reference.kind === "skill" ? "font-mono" : ""}`}
            tabIndex={0} aria-label={data?.excerptLabel}>
            {excerpt.slice(0, excerptLimit)}
          </div>
          {excerpt.length > excerptLimit && <p className="mt-1 text-xs text-muted-foreground">仅显示开头 {excerptLimit} 字</p>}
        </div>}
      </DialogContent>
    </Dialog>
  );
}
