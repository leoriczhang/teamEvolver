import { api, getActiveTenantId } from "@/api/client";
import { EntityReferences, type MASessionReference } from "@/components/EntityReferences";
import {
Empty,
ErrorText,
ListViewport,
PaginationControls,
Pill,
usePagedItems,
UserBadge,
} from "@/components/common";
import {
Dialog,
DialogContent,
DialogHeader,
DialogTitle,
} from "@/components/ui/dialog";
import { type SessionDetail,type SessionJudgeDetail,type SessionJudgeReasons,type SessionProcess } from "@/features/sessions/api/client";
import { type EvidenceClassification } from "@/features/skills/api/client";
import { fmtTime } from "@/lib/format";
import { useEffect,useState } from "react";
import SessionToolCalls from "./SessionToolCalls";
import SessionStages from "./SessionStages";
import SessionSkillVersions from "./SessionSkillVersions";

export type SessTab = "detail" | "process";

function StatusBadge({ status }: { status?: string }) {
  if (status === "consumed") return <Pill tone="green">已消费</Pill>;
  if (status === "queued") return <Pill tone="amber">排队中</Pill>;
  return <Pill tone="gray">{status || "-"}</Pill>;
}

const GOOD_CASE_THRESHOLD = 0.6;

function casePill(score?: number | null) {
  if (score == null || typeof score !== "number") {
    return <Pill tone="gray">未评分</Pill>;
  }
  return score >= GOOD_CASE_THRESHOLD ? (
    <Pill tone="green">Good Case</Pill>
  ) : (
    <Pill tone="red">Bad Case</Pill>
  );
}

type ReferenceContext = { connectionId?: string; maSession?: MASessionReference };

function ValueJudgeBadges({ value, ...references }: ReferenceContext & { value?: SessionDetail["value_judge"] }) {
  if (!value || !value.decision) return null;
  const tone =
    value.decision === "valuable" ? "green" : value.decision === "chitchat" ? "gray" : "amber";
  const labels: Record<string, string> = {
    valuable: "有价值会话",
    chitchat: "闲聊",
  };
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
      <Pill tone={tone}>{labels[value.decision] || value.decision}</Pill>
      {value.confidence != null && (
        <span className="text-muted-foreground">
          置信度 {Math.round(value.confidence * 100)}%
        </span>
      )}
      {value.reason && <span className="text-muted-foreground">· <EntityReferences text={value.reason} {...references} /></span>}
    </div>
  );
}

const JUDGE_DIMENSIONS: [keyof SessionJudgeReasons & keyof SessionJudgeDetail, string][] = [
  ["task_completion", "任务完成"],
  ["response_quality", "回答质量"],
  ["efficiency", "效率"],
  ["tool_usage", "工具使用"],
];

function JudgeCard({ judge, ...references }: ReferenceContext & { judge?: SessionJudgeDetail }) {
  if (!judge || (judge.overall_score == null && !judge.rationale && !judge.reasons)) return null;
  const score = judge.overall_score;
  const reasons = judge.reasons || {};
  const reasonRows = JUDGE_DIMENSIONS.filter(([key]) => (reasons[key] || []).length > 0);
  return (
    <div className="mb-3 rounded-md border border-border bg-background/70 p-2.5 text-xs">
      <div className="mb-1.5 flex flex-wrap items-center gap-2">
        <span className="font-semibold text-muted-foreground">会话评审打分</span>
        {casePill(score)}
        {score != null && (
          <span className="font-mono font-semibold">综合 {score.toFixed(2)}</span>
        )}
      </div>
      {score != null && (
        <div className="mb-1.5 flex flex-wrap gap-x-3 gap-y-1 text-muted-foreground">
          {JUDGE_DIMENSIONS.filter(([key]) => {
            const v = judge[key];
            return typeof v === "number";
          }).map(([key, label]) => (
            <span key={key}>
              {label}{" "}
              <span className="font-mono">{(judge[key] as number).toFixed(2)}</span>
            </span>
          ))}
        </div>
      )}
      {reasonRows.length > 0 && (
        <div className="mb-1.5 space-y-1.5">
          {reasonRows.map(([key, label]) => (
            <div key={key}>
              <div className="font-semibold text-muted-foreground">
                {label}
                {typeof judge[key] === "number" && (
                  <span className="ml-1 font-mono">{(judge[key] as number).toFixed(2)}</span>
                )}
                ：
              </div>
              <ul className="ml-4 list-disc space-y-0.5 leading-relaxed text-muted-foreground">
                {(reasons[key] || []).map((item, i) => (
                  <li key={i}><EntityReferences text={item} {...references} /></li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
      {judge.rationale && (
        <div className="leading-relaxed text-muted-foreground"><EntityReferences text={judge.rationale} {...references} /></div>
      )}
    </div>
  );
}

function isNoActionNormal(c: NonNullable<SessionProcess["cycles"]>[number], evos: unknown[]) {
  return (
    !evos.length &&
    !c.had_processing_error &&
    Number(c.sessions || 0) > 0 &&
    Number(c.skill_groups || 0) > 0 &&
    Number(c.actions || 0) === 0 &&
    Number(c.uploaded_skills || 0) === 0 &&
    Number(c.candidates_queued || 0) === 0
  );
}

function EvidenceRouting({ value }: { value?: EvidenceClassification }) {
  const rows = [
    ["团队 SOP", value?.team_skill || []],
    ["用户 Memory 候选", value?.user_memory || []],
    ["当前任务要求", value?.task_requirement || []],
    ["运行时问题", value?.agent_runtime || []],
    ["证据不足", value?.insufficient_evidence || []],
  ] as const;
  const populated = rows.filter(([, items]) => items.length);
  if (!populated.length) return null;

  const describe = (item: string | Record<string, unknown>) => {
    if (typeof item === "string") return item;
    for (const key of ["claim", "preference", "requirement", "issue", "observation", "reason"]) {
      if (typeof item[key] === "string" && item[key]) return String(item[key]);
    }
    return JSON.stringify(item);
  };

  return (
    <div className="mt-2 rounded-md border border-border bg-background/70 p-2.5 text-xs">
      <div className="mb-1.5 font-semibold text-muted-foreground">证据归属</div>
      <div className="space-y-1.5">
        {populated.map(([label, items]) => (
          <div key={label}>
            <span className="font-medium">{label} ({items.length})</span>
            <span className="text-muted-foreground">：{items.slice(0, 2).map(describe).join("；")}</span>
          </div>
        ))}
      </div>
      {(value?.user_memory?.length || 0) > 0 && (
        <div className="mt-2 text-muted-foreground">
          此处仅为个人记忆候选，尚未写入用户 Memory。
        </div>
      )}
    </div>
  );
}

export default function SessionModal({
  sid,
  initialTab,
  open,
  onClose,
  canDistill = false,
}: {
  sid: string | null;
  initialTab: SessTab;
  open: boolean;
  onClose: () => void;
  canDistill?: boolean;
}) {
  const [tab, setTab] = useState<SessTab>(initialTab);
  const [detail, setDetail] = useState<SessionDetail | null>(null);
  const [process, setProcess] = useState<SessionProcess | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab, sid]);

  useEffect(() => {
    if (!open || !sid) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    const p =
      tab === "detail"
        ? api<SessionDetail>(`/api/sessions/${encodeURIComponent(sid)}/content`).then((d) => {
            if (!cancelled) setDetail(d);
          })
        : api<SessionProcess>(`/api/sessions/${encodeURIComponent(sid)}/stages`).then(
            (d) => {
              if (!cancelled) setProcess(d);
            }
          );
    p.catch((e) => {
      if (!cancelled) setError(e.message);
    }).finally(() => {
      if (!cancelled) setLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, [open, sid, tab]);

  const title = detail?.summary?.title || "会话详情";
  const experienceUrl = new URL(window.location.href);
  experienceUrl.searchParams.set("view", "experience-library");
  experienceUrl.searchParams.delete("session_ref");
  experienceUrl.searchParams.delete("tab");
  if (sid) experienceUrl.searchParams.set("experience_session", sid);

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="max-h-[92vh] w-[calc(100vw-24px)] min-w-0 !max-w-[1280px] overflow-x-hidden overflow-y-auto p-4 sm:p-5">
        <DialogHeader>
          <DialogTitle>{tab === "detail" ? title : "会话详情"}</DialogTitle>
        </DialogHeader>

        {/* tabs */}
        <div className="flex flex-wrap gap-1.5">
          {(["detail", "process"] as SessTab[]).map((t) => (
            <button
              key={t}
              type="button"
              aria-pressed={t === tab}
              onClick={() => setTab(t)}
              className="selection-control rounded-md border border-border px-3.5 py-1 text-xs font-semibold hover:bg-muted"
            >
              {t === "detail" ? "会话内容" : "进化过程"}
            </button>
          ))}
          {canDistill && sid && <a href={experienceUrl.search} className="rounded-md border border-border px-3.5 py-1 text-xs font-semibold hover:bg-muted">
            提炼为 Skill 经验
          </a>}
        </div>

        {loading ? (
          <Empty>加载中…</Empty>
        ) : error ? (
          <ErrorText>加载失败：{error}</ErrorText>
        ) : tab === "detail" ? (
          <DetailBody d={detail} archiveId={sid || ""} />
        ) : (
          <ProcessBody p={process} sid={sid || ""} />
        )}
      </DialogContent>
    </Dialog>
  );
}

function DetailBody({ d, archiveId }: { d: SessionDetail | null; archiveId: string }) {
  const summary = d?.summary || {};
  const meta = d?.meta || {};
  const metrics = d?.metrics || {};
  const turns = d?.turns || [];
  const turnsPager = usePagedItems(turns);
  if (!d) return null;
  const sourceId = meta.ma_parent_session_id || d.runtime_context?.source_session_id;
  const references = {
    connectionId: d.runtime?.connection_id,
    maSession: sourceId && archiveId ? { archiveId, sourceId } : undefined,
  };
  const identity: [string, string][] = [
    ["User ID", meta.user_id || ""],
    ["Trace ID", meta.trace_id || ""],
  ];
  return (
    <div className="space-y-3 text-sm">
      <div>
        <div className="mb-1.5 text-xs font-semibold text-muted-foreground">
          提交人 / 状态 / 轮数
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <UserBadge name={summary.user_alias} />
          {meta.user_attribution === "connection_default" && <span className="text-xs text-muted-foreground">默认归属</span>}
          <span className="text-muted-foreground">·</span>
          <StatusBadge status={summary.status} />
          <span className="text-muted-foreground">·</span>
          <span>{summary.num_turns != null ? summary.num_turns : "-"} 轮</span>
          <span className="break-all">会话模型：{summary.models?.join("、") || "未记录"}</span>
        </div>
        {identity.some(([, value]) => value) && (
          <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
            {identity
              .filter(([, value]) => value)
              .map(([label, value]) => (
                <span key={label} className="mono">
                  {label}：{value}
                </span>
              ))}
          </div>
        )}
        {d._summary && <div className="mt-3 space-y-1 text-xs">
          <h4 className="font-semibold">分析摘要</h4>
          <p className="whitespace-pre-wrap break-words text-muted-foreground">
            <EntityReferences text={d._summary} {...references} />
          </p>
        </div>}
        <ValueJudgeBadges value={d.value_judge} {...references} />
        <JudgeCard judge={d.judge} {...references} />
      </div>
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        {[
          ["交互轮次", metrics.interaction_turns ?? summary.num_turns ?? 0],
          ["工具调用", metrics.tool_call_count ?? (d.turns_available ? turns.reduce((n,t) => n+(t.tool_calls?.length || 0),0) : null)],
          ["Total Tokens", metrics.total_tokens],
          ["API 调用", metrics.api_call_count],
        ].map(([label, value]) => (
          <div key={String(label)} className="rounded-lg border border-border bg-surface-subtle p-2.5">
            <div className="text-[11px] font-semibold text-muted-foreground">{label}</div>
            <div className="mt-1 text-lg font-bold">{value == null ? "—" : Number(value).toLocaleString()}</div>
          </div>
        ))}
      </div>
      <SkillPills title="Injected Skills（本轮系统提示词实际暴露）" skills={d.injected_skills || []} />
      <SkillPills title="Used Skills（实际调用 skill_view）" skills={d.used_skills || []} tone="green" />
      <SessionSkillVersions rows={Array.isArray(d.skill_versions) ? d.skill_versions : []} />
      {d.system_prompt && (
        <details className="rounded-lg border border-border p-3">
          <summary className="cursor-pointer text-xs font-semibold">查看完整 System Prompt</summary>
          <pre className="mt-2 max-h-[320px] overflow-auto whitespace-pre-wrap text-[11px] text-muted-foreground">
            {d.system_prompt}
          </pre>
        </details>
      )}
      {!d.turns_available || !turns.length ? (
        <Empty>
          此会话已被消费且早于内容归档上线，仅存元数据（无正文可回看）。此后新消费的会话都会保留正文。
        </Empty>
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface-subtle px-3 py-2.5 text-xs">
            <div className="flex items-center gap-2">
              <span className="font-semibold">会话原文</span>
              <Pill tone="blue">{turns.length} 轮</Pill>
            </div>
            <span className="text-muted-foreground">
              {d.turns_source === "archive" ? "来自归档快照" : "来自 Session payload"}
            </span>
          </div>
          <div className="space-y-3">
            {turnsPager.items.map((t, i) => (
              <div
                key={`${t.turn_num ?? "turn"}-${turnsPager.start + i}`}
                className="relative min-w-0 rounded-lg border border-border bg-background p-4 pl-5"
              >
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-accent-soft text-[11px] font-bold text-accent">
                      {t.turn_num != null ? t.turn_num : "?"}
                    </span>
                    <span className="text-xs font-semibold">第 {t.turn_num != null ? t.turn_num : "?"} 轮</span>
                    <span className="break-all text-xs text-muted-foreground">调用模型：{t.models?.join("、") || "未记录"}</span>
                    {t.archive_sources?.map((ref, j) => <a key={`${ref.session_id}:${ref.turn_num}`}
                      href={`?${new URLSearchParams({view:"dashboard",tenant:getActiveTenantId(),session_ref:ref.session_id})}`}
                      target="_blank" rel="noopener noreferrer" className="link text-xs">
                      {t.archive_sources!.length > 1 ? `来源 ${j+1}` : "原始批次"} · 第 {ref.turn_num} 轮
                    </a>)}
                  </div>
                  <div className="text-[11px] text-muted-foreground">
                    工具调用 {t.tool_calls?.length || 0}
                  </div>
                </div>
                <SkillPills title="Injected" skills={t.injected_skills || []} compact />
                <SkillPills title="Used" skills={t.used_skills || []} tone="green" compact />
                {t.prompt_text && (
                  <div className="bubble user">
                    <div className="mb-1 text-[11px] font-semibold text-muted-foreground">
                      👤 用户
                    </div>
                    {t.prompt_text}
                  </div>
                )}
                {t.response_text && (
                  <div className="bubble asst">
                    <div className="mb-1 text-[11px] font-semibold text-muted-foreground">
                      🤖 助手
                    </div>
                    {t.response_text}
                  </div>
                )}
                {!!(t.tool_calls?.length || t.tool_results?.length) && (
                  <SessionToolCalls calls={t.tool_calls || []} results={t.tool_results || []} />
                )}
              </div>
            ))}
          </div>
          <PaginationControls {...turnsPager} onPageChange={turnsPager.setPage} />
        </>
      )}
    </div>
  );
}

function SkillPills({
  title,
  skills,
  tone = "blue",
  compact = false,
}: {
  title: string;
  skills: string[];
  tone?: "blue" | "green";
  compact?: boolean;
}) {
  if (!skills.length) return compact ? null : (
    <div className="text-xs text-muted-foreground">{title}：无</div>
  );
  return (
    <div className={compact ? "mb-2" : ""}>
      <div className="mb-1.5 text-[11px] font-semibold text-muted-foreground">{title}</div>
      <div className="flex flex-wrap gap-1.5">
        {skills.map((skill) => <Pill key={skill} tone={tone}>{skill}</Pill>)}
      </div>
    </div>
  );
}

function ProcessBody({ p, sid }: { p: SessionProcess | null; sid: string }) {
  const cycles = p?.cycles || [];
  const cyclesPager = usePagedItems(cycles);
  if (p?.stages?.length) return <SessionStages sid={sid} stages={p.stages} />;
  if (!cycles.length) {
    return (
      <Empty>
        该会话尚未进入任何已完成的进化周期（可能仍在排队，或所在周期未产生记录）。
      </Empty>
    );
  }
  return (
    <div className="space-y-3 text-sm">
      <ListViewport maxHeight="560px">
        {cyclesPager.items.map((c, i) => {
          const j = c.judge || {};
          const evos = c.evolutions || [];
          const noActionNormal = isNoActionNormal(c, evos);
          return (
            <div key={`${c.timestamp || "cycle"}-${cyclesPager.start + i}`} className="rounded-lg border border-border p-4">
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
              <span>
                🕑 {fmtTime(c.timestamp)} &nbsp;·&nbsp; 本周期 {c.sessions ?? "?"} 会话 /{" "}
                {c.skill_groups ?? "?"} 技能组 / 上传 {c.uploaded_skills ?? 0} / 候选{" "}
                {c.candidates_queued ?? 0}
              </span>
              {noActionNormal && <Pill tone="blue">无需进化</Pill>}
            </div>
            <div className="mb-3">
              <div className="mb-1.5 text-xs font-semibold text-muted-foreground">
                会话评审
              </div>
              {j.overall_score == null && !j.rationale ? (
                <span className="text-xs text-muted-foreground">
                  本周期无该会话的评审明细
                </span>
              ) : (
                <JudgeCard judge={j} />
              )}
            </div>
            <div>
              <div className="mb-1.5 text-xs font-semibold text-muted-foreground">
                本会话相关的技能进化
              </div>
              {evos.length ? (
                <div className="space-y-2.5">
                  {evos.map((e, k) => {
                    const reason = e.reason || e.rationale || "";
                    return (
                      <div key={k} className="rounded-lg border border-line bg-surface-subtle p-3">
                        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="mono text-xs font-semibold">{e.skill_name || "-"}</span>
                            <Pill tone="blue">{e.action || "-"}</Pill>
                            {e.uploaded ? <Pill tone="green">已上传</Pill> : <Pill tone="gray">未上传</Pill>}
                          </div>
                          {e.version != null && <span className="text-xs text-muted-foreground">v{e.version}</span>}
                        </div>
                        {reason ? (
                          <div className="mt-2 text-xs leading-relaxed text-muted-foreground"><EntityReferences text={reason} /></div>
                        ) : null}
                        <EvidenceRouting value={e.evidence_classification} />
                      </div>
                    );
                  })}
                </div>
              ) : (
                noActionNormal ? (
                  <div className="rounded-lg border border-border bg-background/60 p-3 text-xs leading-relaxed text-muted-foreground">
                    <Pill tone="blue">流程正常</Pill>
                    <div className="mt-2">
                      该会话已完成评审与 Skill 分组，planner 判断当前 Skill 无需优化，也无需创建新 Skill。
                    </div>
                  </div>
                ) : (
                  <div className="text-xs text-muted-foreground">
                    本会话未直接触发技能变更（可能仅参与聚合评估）。
                  </div>
                )
              )}
            </div>
            </div>
          );
        })}
      </ListViewport>
      <PaginationControls {...cyclesPager} onPageChange={cyclesPager.setPage} />
    </div>
  );
}
