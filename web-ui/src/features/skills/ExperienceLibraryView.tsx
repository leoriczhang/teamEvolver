import { api } from "@/api/client";
import { Empty, ErrorText } from "@/components/common";
import { MarkdownDocument } from "@/components/MarkdownWorkspace";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { type SkillListResp } from "@/features/skills/api/client";
import { EXPERIENCE_PREFIX, isExperiencePath } from "@/features/skills/experiencePaths";
import { BookOpenText, ChevronRight, FileText, RefreshCw, Search } from "lucide-react";
import { useEffect, useRef, useState } from "react";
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
const skillKey = (skill: Skill) => JSON.stringify([skill.connection, skill.name]);
const fileName = (path: string) => path.slice(EXPERIENCE_PREFIX.length);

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
  const [selectedSkill, setSelectedSkill] = useState("");
  const [selectedPath, setSelectedPath] = useState("");
  const [noteResult, setNoteResult] = useState<{ key: string; file?: Note; error?: string }>();
  const [outline, setOutline] = useState<{ key: string; headings: Array<{ id: string; text: string }> }>();
  const documentRef = useRef<HTMLDivElement>(null);
  const [tab, setTab] = useState<"published" | "drafts">("published");
  const [error, setError] = useState("");
  const [unavailable, setUnavailable] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [draftError, setDraftError] = useState("");
  const [showDistill, setShowDistill] = useState(() =>
    new URLSearchParams(window.location.search).has("experience_session"));
  const search = query.trim().toLowerCase();
  const matches = (value: string) => value.toLowerCase().includes(search);
  const visible = skills.filter(skill => skill.paths.length &&
    [skill.name, skill.source, ...skill.paths].some(matches),
  );
  const selection = visible.find(skill => skillKey(skill) === selectedSkill) ?? visible[0];
  const files = selection ? selection.paths.filter(file =>
    matches(selection.name) || matches(selection.source) || matches(file)) : [];
  const path = files.includes(selectedPath) ? selectedPath : files[0];
  const connection = selection?.connection;
  const name = selection?.name;
  const noteKey = JSON.stringify([connection, name, path, refresh]);
  const reading = noteResult?.key === noteKey ? noteResult : undefined;
  const headings = outline?.key === noteKey ? outline.headings : [];

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setError("");
    setUnavailable([]);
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
    if (!active || tab !== "published" || !name || connection == null || !path) return;
    const controller = new AbortController();
    const args = new URLSearchParams({ path, connection_id: connection });
    api<Note>(`/api/replay-lab/workspace/${encodeURIComponent(name)}/file?${args}`, {
      headers: { "X-MA-Connection-Id": connection }, signal: controller.signal,
    }).then(file => {
      if (!controller.signal.aborted) setNoteResult({ key: noteKey, file });
    }).catch((e: Error) => {
      if (!controller.signal.aborted) setNoteResult({ key: noteKey, error: e.message });
    });
    return () => controller.abort();
  }, [active, connection, name, noteKey, path, tab]);

  useEffect(() => {
    if (!active || !reading?.file?.content || tab !== "published") return;
    const nodes = documentRef.current?.querySelectorAll<HTMLElement>("h2[id], h3[id]");
    const headings = Array.from(nodes ?? []).flatMap(node => {
      const text = node.textContent?.trim();
      return text ? [{ id: node.id, text }] : [];
    });
    setOutline({ key: noteKey, headings });
  }, [active, noteKey, reading, tab]);

  if (!active) return null;
  const pendingDrafts = drafts.filter(draft => draft.status !== "published");
  const publishedSkills = skills.filter(skill => skill.paths.length > 0);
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
    <section aria-label="Skill 经验" className="workspace-page experience-page">
      <div className="workspace-hero workspace-hero-lavender">
        <BookOpenText className="workspace-hero-art" aria-hidden="true" />
        <div>
          <div className="workspace-kicker">SKILL REFERENCES</div>
          <h2>按主题查找经验</h2>
          <p>找到适用场景，直接阅读做法和验收方式。</p>
          {!loading && !error && <div className="workspace-tags">
            <span>{publishedSkills.length} 个 Skill{unavailable.length ? " 已读取" : ""}</span>
            <span>{publishedSkills.reduce((sum, skill) => sum + skill.paths.length, 0)} 篇已发布</span>
          </div>}
        </div>
        <div className="workspace-hero-actions">
          {canManage && <Button variant={showDistill ? "secondary" : "default"} size="sm"
            aria-expanded={showDistill} onClick={() => setShowDistill(value => !value)}>
            {showDistill ? "收起历史提炼" : "从历史会话提炼"}
          </Button>}
          <Button variant="outline" size="sm" onClick={() => setRefresh(value => value + 1)} disabled={loading}>
            <RefreshCw aria-hidden="true" className="size-4" />刷新
          </Button>
        </div>
      </div>
      {canManage && showDistill && <ManualExperiencePanel targets={skills} loading={loading} />}
      <div className="workspace-tools">
        <div className="workspace-switch" role="group" aria-label="经验状态">
          <button type="button" aria-pressed={tab === "published"} onClick={() => setTab("published")}>已发布经验</button>
          <button type="button" aria-pressed={tab === "drafts"} onClick={() => setTab("drafts")}>
            待发布经验{pendingDrafts.length > 0 && <span aria-hidden="true">{pendingDrafts.length}</span>}
          </button>
        </div>
        <label className="workspace-search">
          <Search aria-hidden="true" size={15} />
          <Input aria-label="搜索 Skill 或经验文件" placeholder="搜索 Skill 或经验文件" value={query}
            onChange={event => setQuery(event.target.value)} />
        </label>
      </div>
      {tab === "drafts" ? (
        <div className="workspace-panel experience-drafts">
          <div className="workspace-panel-heading">
            <h2>待发布经验</h2>
            <span className="workspace-caption">经验随 Skill 候选一起发布</span>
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
                    {draft.target_candidate_id && (
                      <a className="workspace-related-link mb-2" href={`?view=candidates&candidate=${encodeURIComponent(draft.target_candidate_id)}`}>
                        打开所属候选
                      </a>
                    )}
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
          {!visibleDrafts.length && !draftError &&
            <Empty>{pendingDrafts.length ? "没有匹配的待审经验。" : "暂无待发布经验。"}</Empty>}
        </div>
      ) : (
        <div className="workspace-library">
          <aside className="workspace-panel workspace-directory" aria-label="经验目录">
            <div className="workspace-panel-heading"><h2>经验目录</h2><span className="workspace-caption">{visible.length} 个 Skill</span></div>
            {loading ? <Empty>正在读取已发布 Skill…</Empty> : error ? <ErrorText>{error}</ErrorText> : <>
              {!!unavailable.length && <p role="status" className="workspace-directory-notice">暂时无法读取：{unavailable.join("、")}。</p>}
              <ul className="workspace-directory-list">
                {visible.map(skill => {
                  const key = skillKey(skill);
                  const current = selection && skillKey(selection) === key;
                  return <li key={key}>
                    <button type="button" className="workspace-directory-item" aria-pressed={!!current}
                      onClick={() => { setSelectedSkill(key); setSelectedPath(""); }}>
                      <span className="workspace-icon workspace-lavender"><BookOpenText size={16} aria-hidden="true" /></span>
                      <span className="workspace-directory-copy"><strong>{skill.name}</strong>
                        <small>{skill.source}{skill.version ? ` · v${skill.version}` : ""} · {skill.paths.length} 篇</small></span>
                      <ChevronRight size={14} aria-hidden="true" />
                    </button>
                    {current && <nav aria-label="经验文件" className="experience-files">
                      {files.map(file => <button key={file} type="button" aria-current={file === path ? "page" : undefined}
                        onClick={() => setSelectedPath(file)} title={file}>
                        <FileText aria-hidden="true" size={14} /><span>{fileName(file)}</span>
                      </button>)}
                    </nav>}
                  </li>;
                })}
              </ul>
              {!visible.length && <Empty>{search ? "没有匹配的 Skill 或经验文件。" : "暂无已发布经验。"}</Empty>}
            </>}
          </aside>
          <div className="workspace-panel experience-reader" aria-label="经验正文">
            {selection && path ? <>
              <header className="experience-reader-head">
                <div className="workspace-kicker">EXPERIENCE NOTE / {String(files.indexOf(path) + 1).padStart(2, "0")}</div>
                <div className="workspace-tags">
                  <span>{selection.name}</span><span>{selection.source}</span>
                  {!!(reading?.file?.version ?? selection.version) && <span>v{reading?.file?.version ?? selection.version}</span>}
                </div>
                <p title={path}>{path}</p>
              </header>
              <div className={`experience-reader-body${headings.length ? " has-outline" : ""}`}>
                <div ref={documentRef} className="min-w-0">
                {reading?.error ? <ErrorText>读取经验失败：{reading.error}</ErrorText>
                  : !reading ? <Empty>正在读取 Markdown…</Empty>
                    : typeof reading.file?.content === "string" ? <MarkdownDocument content={reading.file.content} />
                      : <Empty>此文件无法预览。</Empty>}
                </div>
                {!!headings.length && <nav className="experience-outline" aria-label="正文目录">
                  <h3>正文目录</h3>
                  {headings.map(({ id, text }) => <button key={id} type="button" onClick={() => {
                    const target = Array.from(documentRef.current?.querySelectorAll<HTMLElement>("[id]") ?? [])
                      .find(node => node.id === id);
                    target?.scrollIntoView({ block: "start" });
                  }}>{text}</button>)}
                </nav>}
              </div>
            </> : <div className="workspace-placeholder">
              <BookOpenText aria-hidden="true" size={26} /><h2>经验正文</h2>
              <p>{loading ? "正在加载经验目录…" : "从左侧选择一个 Skill，阅读已发布的经验。"}</p>
            </div>}
          </div>
        </div>
      )}
    </section>
  );
}
