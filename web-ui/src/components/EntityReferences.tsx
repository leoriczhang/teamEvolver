import { BookOpen, Database, ExternalLink, FileDiff, ListChecks, MessageSquare } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, getSkillConnectionId } from "@/api/client";
import { EntityReferencePreview, type EntityReference } from "./EntityReferencePreview";
import { maSessionUrl } from "./maSessionLink";

const targets = {
  skill: { view: "skills", param: "skill_ref" },
  session: { view: "dashboard", param: "session_ref" },
} as const;
type PermalinkEntity = keyof typeof targets;

const badges = {
  skill: { label: "Skill", icon: BookOpen, color: "bg-violet-50 text-violet-800 hover:bg-violet-100" },
  session: { label: "会话", icon: MessageSquare, color: "bg-sky-50 text-sky-800 hover:bg-sky-100" },
  candidate: { label: "候选版本", icon: FileDiff, color: "bg-amber-50 text-amber-900 hover:bg-amber-100" },
  dataset: { label: "数据集", icon: Database, color: "bg-teal-50 text-teal-800 hover:bg-teal-100" },
  case: { label: "回放用例", icon: ListChecks, color: "bg-indigo-50 text-indigo-800 hover:bg-indigo-100" },
} as const;
const tagPattern = /<(skill|session|candidate|dataset|case)>([^<>]+)<\/\1>/g;

function isIdentifier(value: string) {
  return !!value && value === value.trim() && value !== "." && value !== ".."
    && !/[/\\<>?#\p{Cc}]/u.test(value);
}

export function readEntityReference(entity: PermalinkEntity) {
  const params = new URLSearchParams(window.location.search);
  const target = targets[entity];
  const value = params.get(target.param) || "";
  const view = params.get("view");
  return (view === target.view || (entity === "skill" && view === "workspace")) && isIdentifier(value) ? value : "";
}

export function clearEntityReference(entity: PermalinkEntity) {
  const url = new URL(window.location.href);
  if (!url.searchParams.has(targets[entity].param)) return;
  url.searchParams.delete(targets[entity].param);
  window.history.replaceState(null, "", url);
}

export type MASessionReference = { archiveId: string; sourceId: string };

export const entityBadgeClass = "mx-0.5 inline-flex max-w-full cursor-pointer items-center gap-1 rounded-md px-1.5 py-0.5 align-baseline text-[0.92em] font-medium leading-tight focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent";

function MASessionLink({ id }: { id: string }) {
  return <a href={maSessionUrl(id)} target="_blank" rel="noopener noreferrer"
    title="在新标签页打开 MA 原会话" aria-label={`在 MA 打开会话：${id}`}
    onClick={event => event.stopPropagation()} className={`${entityBadgeClass} ${badges.session.color}`}>
    <MessageSquare aria-hidden="true" className="size-3 shrink-0" />
    <span className="min-w-0 truncate">{id}</span>
    <ExternalLink aria-hidden="true" className="size-3 shrink-0" />
  </a>;
}

function ArchivedMASessionLink({ id, fallback }: { id: string; fallback: ReactNode }) {
  const [resolved, setResolved] = useState<{ archiveId: string; sourceId?: string }>();
  useEffect(() => {
    const controller = new AbortController();
    void api<{ meta?: { ma_parent_session_id?: string } }>(
      `/api/sessions/${encodeURIComponent(id)}`, { signal: controller.signal },
    ).then(
      item => { if (!controller.signal.aborted) setResolved({ archiveId: id, sourceId: item.meta?.ma_parent_session_id }); },
      () => { if (!controller.signal.aborted) setResolved({ archiveId: id }); },
    );
    return () => controller.abort();
  }, [id]);
  if (resolved?.archiveId !== id) return <span className="text-muted-foreground">会话</span>;
  return resolved.sourceId && maSessionUrl(resolved.sourceId) ? <MASessionLink id={resolved.sourceId} /> : fallback;
}

export function EntityReferences({ text, connectionId, maSession }: {
  text: string;
  connectionId?: string;
  maSession?: MASessionReference;
}) {
  const [selected, setSelected] = useState<EntityReference | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const parts: ReactNode[] = [];
  let end = 0;
  for (const match of text.matchAll(tagPattern)) {
    const [tag, kind, value] = match;
    const entity = kind as EntityReference["kind"];
    const ids = entity === "case" ? value.split("/") : [value];
    if (ids.length !== (entity === "case" ? 2 : 1) || !ids.every(isIdentifier)) continue;
    const [id, caseId] = ids;
    const start = match.index;
    const { label, icon: Icon, color } = badges[entity];
    const displayId = caseId ?? id;
    const legacyMA = entity === "session" && id.startsWith("session_ma_");
    const caption = legacyMA ? "会话归档" : displayId;
    const fallback = (
      <button key={start} type="button" aria-haspopup="dialog" title={`预览${label}：${value}`}
        aria-label={legacyMA ? "预览会话归档" : `${label}：${displayId}`}
        onClick={event => {
          event.stopPropagation();
          trigger.current = event.currentTarget;
          setSelected({ kind: entity, id, caseId, label, color, Icon, connectionId: connectionId ?? getSkillConnectionId() });
        }}
        className={`${entityBadgeClass} ${color}`}>
        <Icon aria-hidden="true" className="size-3 shrink-0" />
        <span className="min-w-0 truncate">{caption}</span>
      </button>
    );
    const sourceId = entity === "session" ? (maSession?.archiveId === id ? maSession.sourceId : id) : undefined;
    parts.push(text.slice(end, start), sourceId && maSessionUrl(sourceId)
      ? <MASessionLink key={start} id={sourceId} />
      : legacyMA ? <ArchivedMASessionLink key={start} id={id} fallback={fallback} /> : fallback);
    end = start + tag.length;
  }
  return <>{parts}{text.slice(end)}{selected && (
    <EntityReferencePreview reference={selected} trigger={trigger} onClose={() => setSelected(null)} />
  )}</>;
}

export function SessionReference({ id }: { id: string }) {
  return isIdentifier(id) ? <EntityReferences text={`<session>${id}</session>`} /> : <>{id}</>;
}
