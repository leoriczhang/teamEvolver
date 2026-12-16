import { Button } from "@/components/ui/button";
import { api, caseViewPath, fetchCaseAttachment, type CaseAttachment, type CaseSummary,
  type CaseTranscript, type CaseTurn } from "@/features/replay/api/datasets";
import { useEffect, useRef, useState } from "react";

const message = (error: unknown) => error instanceof Error ? error.message : "请稍后重试。";
const labels = { image: "图片", video: "视频", audio: "音频", file: "文件" };

function mergeTurns(previous: CaseTurn[], next: CaseTurn[]): CaseTurn[] {
  const last = previous[previous.length - 1];
  const [continued, ...rest] = next;
  return last && continued?.turn === last.turn
    ? [...previous.slice(0, -1), { turn: last.turn, prompt_text: last.prompt_text + continued.prompt_text,
      response_text: last.response_text + continued.response_text }, ...rest]
    : [...previous, ...next];
}

export default function DatasetCaseInputs({ path, summary }: { path: string; summary: CaseSummary }) {
  const { dataset_revision: revision, has_session_snapshot: hasDialogue } = summary;
  const [turns, setTurns] = useState<CaseTurn[]>([]);
  const [original, setOriginal] = useState<CaseAttachment[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [request, setRequest] = useState<{ cursor?: string }>({});
  const [loading, setLoading] = useState(hasDialogue);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!hasDialogue) return;
    const controller = new AbortController();
    const url = caseViewPath(path, "transcript", revision, request.cursor ? { cursor: request.cursor } : undefined);
    void api<CaseTranscript>(url, { signal: controller.signal }).then(value => {
      if (controller.signal.aborted) return;
      setTurns(previous => mergeTurns(request.cursor ? previous : [], value.turns));
      if (value.original_attachments) setOriginal(value.original_attachments);
      setNext(value.next_cursor);
      setLoading(false);
    }, err => {
      if (controller.signal.aborted) return;
      setError(message(err));
      setLoading(false);
    });
    return () => controller.abort();
  }, [hasDialogue, path, revision, request]);

  function load(cursor?: string) {
    setError("");
    setLoading(true);
    setRequest({ cursor });
  }

  const inputs = summary.attachments || [];
  const known = new Set(inputs.map(item => item.sha256).filter(Boolean));
  const originalsOnly = original.filter(item => !item.sha256 || !known.has(item.sha256));
  return <>
    {inputs.length > 0 && <Attachments title="回放输入附件" items={inputs} path={path} revision={revision} />}
    {originalsOnly.length > 0 && <Attachments title="仅在原会话中记录的附件" items={originalsOnly}
      path={path} revision={revision} original />}
    {!inputs.length && !originalsOnly.length && (!hasDialogue || (!loading && !error)) &&
      <p className="text-sm text-muted-foreground">未记录输入附件。</p>}
    {hasDialogue && <section className="rounded-lg border p-3" aria-label="原始对话">
      <h3 className="font-semibold">原始对话</h3>
      {turns.map(turn => <article className="mt-3 space-y-2 border-t pt-3" key={turn.turn}>
        <h4 className="text-xs font-semibold text-muted-foreground">第 {turn.turn} 轮</h4>
        <div><span className="text-xs font-semibold text-muted-foreground">用户输入</span>
          <p className="whitespace-pre-wrap break-words">{turn.prompt_text || "（无文字）"}</p></div>
        <div className="rounded bg-muted/50 p-3"><span className="text-xs font-semibold text-muted-foreground">Agent 回复</span>
          <p className="whitespace-pre-wrap break-words">{turn.response_text || "（无文字）"}</p></div>
      </article>)}
      {loading && <p role="status" className="mt-2 text-sm text-muted-foreground">正在加载原始对话…</p>}
      {error ? <div className="mt-2 flex flex-wrap items-center gap-2">
        <p role="alert" className="text-sm text-destructive">原始对话加载失败：{error}</p>
        <Button variant="outline" size="sm" onClick={() => load(request.cursor)}>重试对话</Button>
      </div> : !loading && (next
        ? <Button className="mt-3" variant="outline" size="sm" onClick={() => load(next)}>加载后续对话</Button>
        : turns.length === 0 && <p className="mt-2 text-sm text-muted-foreground">没有可查看的原始对话。</p>)}
    </section>}
  </>;
}

function Attachments({ title, items, path, revision, original = false }: {
  title: string; items: CaseAttachment[]; path: string; revision?: number; original?: boolean;
}) {
  return <section className="rounded-lg border p-3" aria-label={title}>
    <h3 className="font-semibold">{title} · {items.length} 件</h3>
    <div className="mt-2 grid gap-3 sm:grid-cols-2">
      {items.map((item, ordinal) => <AttachmentCard key={item.index ?? `missing-${ordinal}`} item={item}
        name={item.name || `${labels[item.kind]}附件 ${ordinal + 1}`}
        url={item.available && item.index != null ? caseViewPath(path, original ? "original_material" : "material",
          revision, { index: item.index }) : null} />)}
    </div>
  </section>;
}

function AttachmentCard({ item, name, url }: { item: CaseAttachment; name: string; url: string | null }) {
  const card = useRef<HTMLElement>(null);
  const [request, setRequest] = useState(0);
  const [loaded, setLoaded] = useState("");
  const [error, setError] = useState("");
  const [unsupported, setUnsupported] = useState(false);
  useEffect(() => {
    if (!url || item.kind !== "image" || !card.current) return;
    if (typeof IntersectionObserver === "undefined") { setRequest(1); return; }
    const observer = new IntersectionObserver(entries => {
      if (!entries.some(entry => entry.isIntersecting)) return;
      setRequest(value => value || 1);
      observer.disconnect();
    });
    observer.observe(card.current);
    return () => observer.disconnect();
  }, [url, item.kind]);
  useEffect(() => {
    if (!url || !request) return;
    const controller = new AbortController();
    let href = "";
    void fetchCaseAttachment(url, controller.signal).then(blob => {
      if (controller.signal.aborted) return;
      href = URL.createObjectURL(blob);
      setLoaded(href);
    }).catch(err => { if (!controller.signal.aborted) setError(message(err)); });
    return () => {
      controller.abort();
      if (href) URL.revokeObjectURL(href);
    };
  }, [url, request]);
  function load() {
    setError("");
    setRequest(value => value + 1);
  }

  const loading = request > 0 && !loaded && !error;
  return <figure ref={card} className="min-w-0 rounded-lg border p-2">
    <figcaption className="break-all text-sm font-medium">{name}</figcaption>
    <p className="text-xs text-muted-foreground">{labels[item.kind]}{item.source_turn ? ` · 第 ${item.source_turn} 轮` : ""}
      {item.size != null && ` · ${Math.max(1, Math.round(item.size / 1024)).toLocaleString()} KB`}</p>
    {!url ? <p className="mt-2 text-xs text-muted-foreground">只有附件记录，原文件不可预览。</p>
      : !loaded ? (item.kind !== "image" || error
        ? <Button className="mt-2" variant="outline" size="sm" disabled={loading} aria-label={`${error ? "重试" : "加载"} ${name}`} onClick={load}>
          {error ? "重试" : loading ? "正在加载…" : item.kind === "file" ? "准备下载" : `加载${labels[item.kind]}`}
        </Button> : <p role="status" className="mt-2 text-xs text-muted-foreground">正在加载图片…</p>)
      : <>
        {!unsupported && item.kind === "image" && <img className="mt-2 max-h-64 w-full rounded object-contain"
          src={loaded} alt={name} decoding="async" onError={() => setUnsupported(true)} />}
        {!unsupported && item.kind === "video" && <video className="mt-2 max-h-64 w-full rounded bg-black" src={loaded}
          aria-label={name} controls playsInline preload="metadata" onError={() => setUnsupported(true)} />}
        {!unsupported && item.kind === "audio" && <audio className="mt-2 w-full" src={loaded} aria-label={name}
          controls preload="metadata" onError={() => setUnsupported(true)} />}
        {unsupported && <p className="mt-2 text-xs text-muted-foreground">浏览器无法预览这个格式，可以下载原文件。</p>}
        <a className="mt-2 inline-block text-xs text-accent underline" href={loaded} download={name}>下载附件</a>
      </>}
    {error && <p className="mt-2 text-xs text-destructive" role="alert">{error}</p>}
  </figure>;
}
