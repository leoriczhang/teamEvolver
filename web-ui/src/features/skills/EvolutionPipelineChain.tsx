import { Empty, Pill, type PillTone } from "@/components/common";
import type { PipelineGraph, PipelineNode } from "@/features/skills/api/client";
import { GLOSSARY } from "@/lib/glossary";
import { cn } from "@/lib/utils";

export const KIND_TONE: Record<PipelineNode["kind"], PillTone> = {
  io: "gray",
  llm: "blue",
  logic: "purple",
  gate: "amber",
};

export const KIND_LABEL: Record<PipelineNode["kind"], string> = {
  io: "输入/输出",
  llm: "LLM 阶段",
  logic: "逻辑",
  gate: "校验门禁",
};

// Pipeline node id -> glossary key, so the English stage names in node labels
// are explained where they are rendered.
const NODE_TERMS: Record<string, string> = {
  ingest: "ingest",
  analyze_session: "analyze",
  group: "group",
  evolve_skill: "evolve",
  create_skill: "create",
  merge: "merge",
  dataset_synthesis: "dataset",
  validate: "validate",
  replay_checklist: "checklist",
  publish: "publish",
};


export default function PipelineChain({
  graph,
  selectedPrompt,
  onPick,
  loading,
  error,
}: {
  graph: PipelineGraph | null;
  selectedPrompt: string;
  onPick: (stageId: string) => void;
  loading: boolean;
  error: string;
}) {
  if (loading && !graph) {
    return <Empty>链路加载中…</Empty>;
  }
  if (error && !graph) {
    return <Empty>链路加载失败：{error}</Empty>;
  }
  if (!graph?.nodes?.length) {
    return <Empty>暂无链路节点。</Empty>;
  }
  // Derive columns from dependencies; explicit metadata distinguishes
  // concurrent work, alternative Skill paths and the validation join.
  const predecessors = new Map<string, string[]>();
  for (const edge of graph.edges) {
    predecessors.set(edge.to, [...(predecessors.get(edge.to) || []), edge.from]);
  }
  const levelOf = new Map<string, number>();
  const computeLevel = (id: string, seen: Set<string>): number => {
    const cached = levelOf.get(id);
    if (cached !== undefined) return cached;
    // Guard against cycles (the graph is a DAG, but stay defensive).
    if (seen.has(id)) return 0;
    seen.add(id);
    const preds = predecessors.get(id) || [];
    const level = preds.length
      ? Math.max(...preds.map((p) => computeLevel(p, new Set(seen)))) + 1
      : 0;
    levelOf.set(id, level);
    return level;
  };
  for (const node of graph.nodes) computeLevel(node.id, new Set());

  const columns: PipelineNode[][] = [];
  for (const node of graph.nodes) {
    const level = levelOf.get(node.id) ?? 0;
    (columns[level] ||= []).push(node);
  }
  const filledColumns = columns.filter(Boolean);

  return (
    <div className="space-y-3">
      {graph.nodes.some((node) => node.parallel_group) && (
        <div className="rounded-lg border border-blue-200 bg-blue-50/40 px-3 py-2 text-xs text-muted-foreground">
          <span className="font-semibold text-foreground">候选生成与测试集生成并行。</span>
          {" "}两者使用同一批 Session 证据，测试集独立生成；Skill 或业务 Prompt 候选和测试集均完成后汇合验证。
        </div>
      )}
    <div className="flex items-stretch gap-1.5 overflow-x-auto pb-1">
      {filledColumns.map((column, colIndex) => (
        <div key={colIndex} className="flex items-stretch gap-1.5">
          <div
            role={column.some((node) => node.parallel_group) ? "group" : undefined}
            aria-label={column.some((node) => node.parallel_group) ? "候选生成与测试集并行" : undefined}
            className={cn(
              "flex flex-col justify-center gap-2",
              column.some((node) => node.parallel_group) && "rounded-xl border border-blue-200 bg-blue-50/20 p-2",
            )}
          >
            {column.map((node, nodeIndex) => {
              const isLlm = node.kind === "llm";
              const clickable = isLlm && !!node.prompt_id;
              const selected = clickable && node.prompt_id === selectedPrompt;
              const conditional = node.conditional === true;
              // Internal English stage names are explained in the card tooltip
              // (an info button inside the card button would nest controls).
              const glossaryEntry = GLOSSARY[NODE_TERMS[node.id]];
              return (
                <div key={node.id} className="space-y-1.5">
                  {node.branch && node.branch !== column[nodeIndex - 1]?.branch && (
                    <div className="px-1 text-[10px] font-semibold text-muted-foreground">
                      {node.branch === "dataset" ? "测试集 · 独立生成"
                        : node.branch === "prompt" ? "Prompt 与上下文候选" : "候选生成 · 按分组选择路径"}
                    </div>
                  )}
                <button
                  type="button"
                  disabled={!clickable}
                  onClick={() => clickable && node.prompt_id && onPick(node.prompt_id)}
                  title={[
                    conditional
                      ? `${node.description || node.label}（条件触发：仅在满足前置条件时执行）`
                      : node.description,
                    glossaryEntry ? `${glossaryEntry.label}：${glossaryEntry.desc}` : "",
                  ].filter(Boolean).join("\n")}
                  className={cn(
                    "flex w-[150px] flex-col gap-1 rounded-lg border p-2.5 text-left transition-colors",
                    selected
                      ? "border-sidebar-primary bg-accent-soft"
                      : clickable
                        ? "border-blue-300 bg-blue-50/40 hover:border-sidebar-primary"
                        : "border-border bg-surface-subtle",
                    conditional && "border-dashed",
                    !clickable && "cursor-default"
                  )}
                >
                  <span className="flex flex-wrap items-center justify-between gap-1">
                    <Pill tone={KIND_TONE[node.kind]}>{KIND_LABEL[node.kind]}</Pill>
                    <span className="flex items-center gap-1">
                      {conditional && <Pill tone="gray">条件</Pill>}
                      {node.join === "all" && <Pill tone="blue">汇合</Pill>}
                      {node.overridden && <Pill tone="amber">改</Pill>}
                    </span>
                  </span>
                  <span className="text-[12.5px] font-semibold leading-tight">{node.label}</span>
                  <span className="line-clamp-3 text-[10.5px] leading-snug text-muted-foreground">
                    {node.description}
                  </span>
                </button>
                </div>
              );
            })}
            {column.length > 1 && (
              <span className="text-center text-[10px] font-semibold text-muted-soft">
                {column.some((node) => node.parallel_group) ? "同时启动 · 完成后汇合" : "分支"}
              </span>
            )}
          </div>
          {colIndex < filledColumns.length - 1 && (
            <span className="flex items-center text-muted-soft">→</span>
          )}
        </div>
      ))}
    </div>
    </div>
  );
}
