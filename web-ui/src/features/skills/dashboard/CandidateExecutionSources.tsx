import { Bot, ExternalLink } from "lucide-react";
import { useState } from "react";
import { entityBadgeClass, SessionReference } from "@/components/EntityReferences";
import type { Candidate } from "@/features/skills/api/client";

function MAAgentReference({ id }: { id?: string }) {
  if (!id || !/^agent-\d{14}-[a-z0-9]+$/.test(id)) return <>{id || "未记录"}</>;
  const href = `https://console.volcengine.com/ark/region:cn-beijing/managed-agents/agents/${id}`;
  return (
    <a href={href} target="_blank" rel="noopener noreferrer"
      title="在新标签页打开 MA 智能体" aria-label={`在 MA 打开智能体：${id}`}
      onClick={event => event.stopPropagation()}
      className={`${entityBadgeClass} bg-violet-50 text-violet-800 hover:bg-violet-100`}>
      <Bot aria-hidden="true" className="size-3 shrink-0" />
      <span className="min-w-0 truncate">{id}</span>
      <ExternalLink aria-hidden="true" className="size-3 shrink-0" />
    </a>
  );
}

export default function CandidateExecutionSources({ sources }: {
  sources: Candidate["execution_provenance"];
}) {
  const [expanded, setExpanded] = useState(false);

  if (!sources?.length) return null;
  return (
    <details className="rounded-lg border border-border p-3" onToggle={event => setExpanded(event.currentTarget.open)}>
      <summary className="cursor-pointer text-xs font-semibold">
        进化来源 · {sources.length} 份执行快照
      </summary>
      <div className="mt-3 max-h-72 space-y-3 overflow-y-auto text-xs">
        {sources.map((source, index) => (
          <div key={`${source.session_id}-${index}`} className="space-y-1 break-all border-t border-border pt-2">
            {source.session_id && expanded && (
              <div className="font-mono"><SessionReference id={source.session_id} /></div>
            )}
            <div>业务时间：{source.business_time || "未记录"} · 入库时间：{source.ingested_at || "未记录"}</div>
            {source.agents?.map((agent) => (
              <div key={agent.id}>
                Agent：<MAAgentReference id={agent.id} /> · v{agent.version ?? "?"} · 模型：{agent.model?.id || "未记录"}
                {agent.model?.base_url && <span className="ml-2 text-muted-foreground">{agent.model.base_url}</span>}
              </div>
            ))}
            <div>
              环境：{source.environment?.name || "未记录"} · {source.environment?.id || "未记录"}
            </div>
            {source.execution_fingerprint?.environment_hash && (
              <div className="font-mono text-muted-foreground">
                环境配置哈希：{source.execution_fingerprint.environment_hash}
              </div>
            )}
          </div>
        ))}
      </div>
    </details>
  );
}
