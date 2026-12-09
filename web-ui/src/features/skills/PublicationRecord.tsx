import { Pill } from "@/components/common";
import type { SkillPublication } from "./api/client";

const origins = {
  te_original: "TE 原样发布",
  human_revised: "人工修订后发布",
  human_authored: "人工编写发布",
  imported: "导入发布",
  rollback: "回滚发布",
};

export function publicationOrigin(record: SkillPublication) {
  return origins[record.origin];
}

function verification(record: SkillPublication): string {
  switch (record.verification) {
    case "passed": return "回放通过";
    case "partial": return `回放 ${record.passed}/${record.total} 通过`;
    case "failed": return "回放未通过";
    case "inconclusive": return "无有效回放结论";
    case "not_run": return record.origin === "human_revised" ? "修订版未回放" : "未回放";
    case "experience_checked": return "经验轻量检查通过";
    case "unrecorded": return "未记录回放结论";
  }
}

function replayLink(runId: string) {
  const url = new URL(window.location.href);
  url.searchParams.set("view", "replay-history");
  url.searchParams.set("replay_run", runId);
  url.searchParams.delete("candidate");
  return url.href;
}

export default function PublicationRecord({ record }: { record: SkillPublication }) {
  const tone = ["passed", "experience_checked"].includes(record.verification) ? "green"
    : ["failed", "partial", "inconclusive"].includes(record.verification) ? "amber" : "gray";
  const approval = record.approval === "confirmed" && record.verification !== "passed"
    && record.verification !== "experience_checked";
  return <div className="space-y-1 text-xs">
    <div className="flex flex-wrap items-center gap-1.5">
      <Pill tone="blue">{publicationOrigin(record)}</Pill>
      <Pill tone={tone}>{verification(record)}</Pill>
      {approval && <Pill tone="amber">人工确认发布</Pill>}
      <Pill tone="gray">{record.trigger === "automatic" ? "TE 自动发布"
        : record.trigger === "manual" ? "人工手动发布" : "发布方式未记录"}</Pill>
    </div>
    {(record.runs.length > 0 || record.reason || record.actor) && <details>
      <summary className="cursor-pointer text-muted-foreground">发布依据</summary>
      {record.actor && <p>发布操作人：{record.actor}</p>}
      {record.reason && <p className="whitespace-pre-wrap break-words">确认理由：{record.reason}</p>}
      {record.runs.length > 0 && <ul className="my-1 space-y-1">{record.runs.map(run => <li key={run.run_id}>
        <a href={replayLink(run.run_id)} className="break-all underline">{run.run_id}</a>
        {" · "}{run.outcome === "passed" ? "Checklist 通过" : run.outcome === "failed" ? "Checklist 未通过"
          : run.status === "cancelled" ? "回放取消" : run.status === "failed" ? "回放执行失败"
            : run.status === "unfinished" ? "发布时回放未完成" : "未得出结论"}
      </li>)}</ul>}
    </details>}
  </div>;
}
