import { api } from "@/api/client";
import { Empty, ErrorText } from "@/components/common";
import { MarkdownDocument } from "@/components/MarkdownWorkspace";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { type SkillListResp } from "@/features/skills/api/client";
import { EXPERIENCE_PREFIX, isExperiencePath } from "@/features/skills/experiencePaths";
import { ArrowLeft, BookOpenText, FileText, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import ManualExperiencePanel from "./ManualExperiencePanel";

type Connection = { connection_id: string; enabled: boolean; config?: { display_name?: string } };
type Skill = { name: string; version?: number; paths: string[]; connection: string; source: string };
type Note = { content?: string; version?: number };
type Draft = {
  draft_id: string;
  connection_id?: string;
  skill_name: string;
  path: string;
  title: string;
  markdown: string;
  status: "ready_for_review" | "blocked" | "first_entry_replay" | "skill_unavailable" | "candidate" | "published"
    | "candidate_publishing";
  target_candidate_id?: string;
  sources: { session_id: string; turn: number }[];
  source_groups?: string[];
};
const DRAFT_LABEL: Record<Draft["status"], string> = {
  ready_for_review: "待合入 Skill 候选",
  blocked: "待合入 Skill 候选",
  first_entry_replay: "待合入候选 · 将补查阅入口",
  skill_unavailable: "暂未找到目标 Skill",
  candidate: "已在候选中", published: "已发布",
  candidate_publishing: "候选正在写入云端，待回读后可再处理",
};
const draftScope = (draft: Draft) => JSON.stringify([draft.connection_id || "", draft.skill_name]);

async function connections(signal: AbortSignal) {
  const result: Connection[] = [];
  let after = "";
  do {
    const page = await api<{ connections: Connection[]; next_after?: string | null }>(
      `/api/ma/connections?limit=100&after=${encodeURIComponent(after)}`, { signal },
    );
    result.push(...page.connections);
    after = page.next_after || "";
  } while (after && !signal.aborted);
  return result.filter(connection => connection.enabled);
}

export default function ExperienceLibraryView({ active, canManage = false }: { active: boolean; canManage?: boolean }) {
  const [skills, setSkills] = useState<Skill[]>([]);
  const [selection, setSelection] = useState<Skill | null>(null);
  const [path, setPath] = useState("");
  const [note, setNote] = useState<Note | null>(null);
  const [noteError, setNoteError] = useState("");
  const [error, setError] = useState("");
  const [unavailable, setUnavailable] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [draftError, setDraftError] = useState("");
  const [showDistill, setShowDistill] = useState(() =>
    new URLSearchParams(window.location.search).has("experience_session"));

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setError("");
    setUnavailable([]);
    setSelection(null);
    setPath("");
    setSkills([]);
    async function load() {
      const sources = (await connections(signal)).map(connection => ({
        id: connection.connection_id,
        label: connection.config?.display_name || connection.connection_id,
      }));
      if (!sources.length) sources.push({ id: "", label: "团队 Skill" });
      const lists = await Promise.allSettled(sources.map(source =>
        api<SkillListResp>(`/api/skills?connection_id=${encodeURIComponent(source.id)}`, {
          headers: { "X-MA-Connection-Id": source.id }, signal,
        }),
      ));
      if (signal.aborted) return;
      const index = new Map<string, Skill>();
      lists.forEach((list, i) => {
        if (list.status === "rejected") return;
        for (const skill of list.value.skills) {
          const paths = (skill.files ?? [])
            .map(file => typeof file === "string" ? file : file.path)
            .filter(isExperiencePath).sort();
          const connection = skill.connection_id || "";
          index.set(`${connection}:${skill.name}`, {
            name: skill.name, version: skill.version, paths, connection,
            source: sources.find(source => source.id === connection)?.label || "团队 Skill",
          });
        }
      });
      setSkills([...index.values()].sort((a, b) => a.name.localeCompare(b.name) || a.source.localeCompare(b.source)));
      setUnavailable(lists.flatMap((list, i) => list.status === "rejected" ? [sources[i].label] : []));
    }
    void load().catch((e: Error) => {
      if (!signal.aborted) setError(e.message);
    }).finally(() => {
      if (!signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [active, refresh]);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    setDraftError("");
    api<{ drafts: Draft[] }>("/api/skill-evolution/experience/drafts?limit=1000", { signal: controller.signal })
      .then(result => {
        if (!controller.signal.aborted) setDrafts(result.drafts || []);
      })
      .catch((e: Error) => {
        if (!controller.signal.aborted) setDraftError(e.message);
      });
    return () => controller.abort();
  }, [active, refresh]);

  useEffect(() => {
    if (!active || !selection || !path) return;
    const controller = new AbortController();
    const args = new URLSearchParams({ path, connection_id: selection.connection });
    api<Note>(`/api/replay-lab/workspace/${encodeURIComponent(selection.name)}/file?${args}`, {
      headers: { "X-MA-Connection-Id": selection.connection }, signal: controller.signal,
    }).then(file => {
      if (!controller.signal.aborted) setNote(file);
    }).catch((e: Error) => {
      if (!controller.signal.aborted) setNoteError(e.message);
    });
    return () => controller.abort();
  }, [active, selection, path]);

  function openFile(value: string) {
    if (value === path && selection) return;
    setNote(null);
    setNoteError("");
    setPath(value);
  }

  if (!active) return null;
  const search = query.trim().toLowerCase();
  const visible = skills.filter(skill => skill.paths.length &&
    [skill.name, skill.source, ...skill.paths].some(value => value.toLowerCase().includes(search)),
  );
  const pendingDrafts = drafts.filter(draft => draft.status !== "published");
  const draftsBySource = new Map<string, Set<Draft>>();
  const sourceKeys = (draft: Draft) => draft.source_groups ||
    draft.sources.map(({ session_id }) => JSON.stringify([draft.connection_id || "", session_id]));
  for (const draft of drafts) {
    for (const key of sourceKeys(draft)) {
      if (!draftsBySource.has(key)) draftsBySource.set(key, new Set());
      draftsBySource.get(key)?.add(draft);
    }
  }
  function relatedTo(draft: Draft) {
    return [...new Set(sourceKeys(draft).flatMap(key =>
      [...(draftsBySource.get(key) || [])],
    ))].filter(other => other.skill_name !== draft.skill_name).slice(0, 10);
  }
  const visibleDrafts = pendingDrafts.filter(draft => !search ||
    [draft.skill_name, draft.title].some(value => value.toLowerCase().includes(search))
  );
  function addToScope(map: Map<string, Draft[]>, draft: Draft) {
    const scope = draftScope(draft);
    if (!map.has(scope)) map.set(scope, []);
    map.get(scope)?.push(draft);
  }
  const grouped = new Map<string, Draft[]>();
  for (const draft of visibleDrafts) {
    addToScope(grouped, draft);
  }
  return (
    <section aria-label="Skill 经验" className="rounded-lg border border-border bg-card">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-4">
        {selection ? (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <Button variant="ghost" size="sm" onClick={() => { setSelection(null); setPath(""); }}>
              <ArrowLeft className="size-4" /> 返回 Skill 列表
            </Button>
            <div><h2 className="font-mono font-semibold">{selection.name}</h2>
              <div className="text-xs text-muted-foreground">{selection.source}{selection.version ? ` · v${selection.version}` : ""}</div>
            </div>
          </div>
        ) : (
          <div className="flex flex-1 items-center gap-3">
            <Input aria-label="搜索 Skill 或经验文件" placeholder="搜索 Skill 或经验文件" value={query}
              onChange={event => setQuery(event.target.value)} className="max-w-xs" />
            {!loading && <span className="text-xs text-muted-foreground">{visible.length} 个 Skill</span>}
          </div>
        )}
        {canManage && <Button variant={showDistill ? "secondary" : "default"} size="sm"
          aria-expanded={showDistill} onClick={() => setShowDistill(value => !value)}>
          {showDistill ? "收起提炼任务" : "从会话提炼经验"}
        </Button>}
        <Button variant="outline" size="sm" onClick={() => setRefresh(value => value + 1)} disabled={loading}>
          <RefreshCw className="size-4" /> 刷新
        </Button>
      </div>
      {canManage && showDistill && <ManualExperiencePanel targets={skills} loading={loading} />}
      {(pendingDrafts.length > 0 || draftError) && (
        <div className="border-b border-border">
          <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3">
            <div className="text-sm font-medium">
              待发布经验
              <span className="ml-2 text-xs font-normal text-muted-foreground">
                {pendingDrafts.filter(draft => draft.status === "candidate").length} 条已在候选中
              </span>
            </div>
            <span className="text-xs text-muted-foreground">经验随 Skill 候选一起发布</span>
          </div>
          {draftError && <p role="alert" className="px-5 pb-2 text-xs text-destructive">读取经验失败：{draftError}</p>}
          <div className="max-h-[34rem] divide-y divide-border overflow-y-auto" aria-label="待发布经验列表">
            {[...grouped].map(([scope, items]) => {
              const first = items[0];
              const label = `${first.skill_name}${first.connection_id ? ` · ${first.connection_id}` : ""}`;
              return <section key={scope} aria-label={label}>
                <div className="flex flex-wrap items-center justify-between gap-2 bg-muted/30 px-5 py-2">
                  <span className="text-sm font-medium">{label}</span>
                </div>
                <ul className="divide-y divide-border">
                {items.map(draft => (
              <li key={draft.draft_id} className="flex items-start gap-2 px-5 py-3">
                <details>
                  <summary className="cursor-pointer break-words text-sm">
                    {draft.title}
                    <span className="ml-2 text-xs text-muted-foreground">
                      {draft.skill_name} · {DRAFT_LABEL[draft.status]} · {draft.sources.length} 条来源轮次
                    </span>
                  </summary>
                  <div className="ml-4 mt-3">
                    <MarkdownDocument content={draft.markdown} />
                    <ul className="mb-3 text-xs text-muted-foreground" aria-label="来源轮次">
                      {draft.sources.map((source, idx) => (
                        <li key={`${source.session_id}:${source.turn}:${idx}`}>
                          {source.session_id} · 第 {source.turn} 轮
                        </li>
                      ))}
                    </ul>
                    {relatedTo(draft).map(other => (
                      <details key={other.draft_id} className="mb-2 rounded border border-border px-2 py-1 text-xs">
                        <summary className="cursor-pointer">
                          同一会话的关联经验 · {other.skill_name} · {other.title} · {DRAFT_LABEL[other.status]}
                        </summary>
                        <MarkdownDocument content={other.markdown} />
                      </details>
                    ))}
                  </div>
                </details>
              </li>
                ))}
                </ul>
              </section>;
            })}
          </div>
          {!visibleDrafts.length && pendingDrafts.length > 0 &&
            <p className="px-5 py-3 text-sm text-muted-foreground">没有匹配的待审经验。</p>}
        </div>
      )}
      {loading ? <Empty>正在读取已发布 Skill…</Empty> : error ? <ErrorText>{error}</ErrorText> : (
        <>
          {!!unavailable.length && <p role="status" className="border-b border-border px-5 py-3 text-sm text-muted-foreground">
            暂时无法读取：{unavailable.join("、")}。可刷新重试。
          </p>}
          {selection ? (
            <div className="grid min-h-72 md:grid-cols-[minmax(14rem,1fr)_minmax(0,3fr)]">
              <nav aria-label="经验文件" className="space-y-1 border-b border-border bg-muted/30 p-3 md:border-b-0 md:border-r">
                {selection.paths.map(file => (
                  <button key={file} type="button" aria-current={file === path ? "page" : undefined}
                    onClick={() => openFile(file)}
                    className="flex w-full items-start gap-2 rounded-md px-3 py-2 text-left text-xs hover:bg-muted aria-[current=page]:bg-muted aria-[current=page]:font-semibold">
                    <FileText className="mt-0.5 size-4 shrink-0" />
                    <span className="break-all">{file.slice(EXPERIENCE_PREFIX.length)}</span>
                  </button>
                ))}
              </nav>
              <div className="min-w-0 space-y-4 p-5">
                <p className="break-all font-mono text-xs text-muted-foreground">{path}
                  {note?.version && note.version !== selection.version ? ` · 当前 v${note.version}` : ""}
                </p>
                {noteError ? <ErrorText>读取经验失败：{noteError}</ErrorText>
                  : note == null ? <Empty>正在读取 Markdown…</Empty>
                    : typeof note.content === "string" ? <MarkdownDocument content={note.content} />
                      : <Empty>此文件无法预览。</Empty>}
              </div>
            </div>
          ) : visible.length ? (
            <ul className="divide-y divide-border">
              {visible.map(skill => (
                <li key={`${skill.connection}:${skill.name}`}>
                  <button type="button" onClick={() => {
                    setSelection(skill);
                    openFile(skill.paths[0]);
                  }} className="flex w-full items-center gap-3 px-5 py-4 text-left hover:bg-muted/50">
                    <BookOpenText className="size-5 shrink-0 text-muted-foreground" />
                    <span className="min-w-0 flex-1">
                      <span className="block break-all font-mono text-sm font-medium">{skill.name}</span>
                      <span className="text-xs text-muted-foreground">{skill.source}{skill.version ? ` · v${skill.version}` : ""}</span>
                    </span>
                    <span className="text-xs text-muted-foreground">{skill.paths.length} 篇经验</span>
                  </button>
                </li>
              ))}
            </ul>
          ) : <Empty>{search ? "没有匹配的 Skill 或经验文件。" : unavailable.length ? "目前未读到可浏览的经验。"
            : "已发布 Skill 暂无经验 Markdown。候选中的经验发布后会显示在这里。"}</Empty>}
        </>
      )}
    </section>
  );
}
