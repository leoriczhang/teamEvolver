import { api } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { fmtTime } from "@/lib/format";
import { useEffect, useState } from "react";

type Archive = { session_id: string; title: string; business_time: string | null; ingested_at: string };
type Page = { sessions: Archive[]; has_more: boolean };
const pageSize = 8;

export default function HistoricalExperienceSources({ connection, selected, onToggle }: {
  connection: string; selected: string[]; onToggle: (id: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [result, setResult] = useState<{ key: string; page?: Page; error?: string }>();
  const key = new URLSearchParams({
    limit: String(pageSize), offset: String(offset), search: query.trim(),
    connection_id: connection, readable_only: "true",
  }).toString();
  const current = result?.key === key ? result : undefined;

  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api<Page>(`/api/sessions/page?${key}`, { signal: controller.signal })
        .then(page => { if (!controller.signal.aborted) setResult({ key, page }); })
        .catch((error: Error) => { if (!controller.signal.aborted) setResult({ key, error: error.message }); });
    }, 200);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [key]);

  return <fieldset className="space-y-2 rounded-md border border-border bg-background p-3">
    <legend className="px-1 text-sm font-semibold">从归档中选取</legend>
    <Input aria-label="搜索历史会话" value={query} placeholder="按会话标题或 ID 搜索"
      onChange={event => { setQuery(event.target.value); setOffset(0); }} />
    {current?.error && <p role="alert" className="text-sm text-destructive">{current.error}</p>}
    {!current && <p role="status" className="text-xs text-muted-foreground">正在读取归档…</p>}
    {current?.page?.sessions.length === 0 && <p className="text-xs text-muted-foreground">没有匹配的归档。</p>}
    {!!current?.page?.sessions.length && <ul className="max-h-72 divide-y divide-border overflow-auto">
      {current.page.sessions.map(row => {
        const checked = selected.includes(row.session_id);
        return <li key={row.session_id}>
          <label className="flex cursor-pointer items-start gap-2 py-2">
            <input type="checkbox" className="mt-1" checked={checked}
              disabled={!checked && selected.length >= 10} onChange={() => onToggle(row.session_id)} />
            <span className="min-w-0 space-y-0.5">
              <span className="block break-words text-sm font-medium">{row.title}</span>
              <span className="block text-xs text-muted-foreground">
                发生 {row.business_time ? fmtTime(row.business_time) : "未知"} · 入库 {fmtTime(row.ingested_at)}
              </span>
            </span>
          </label>
        </li>;
      })}
    </ul>}
    <div className="flex flex-wrap items-center justify-between gap-2">
      <span className="text-xs text-muted-foreground">已选 {selected.length} / 10</span>
      <div className="flex gap-1">
        <Button type="button" variant="ghost" size="sm" disabled={!offset}
          onClick={() => setOffset(value => Math.max(0, value - pageSize))}>上一页</Button>
        <Button type="button" variant="ghost" size="sm" disabled={!current?.page?.has_more}
          onClick={() => setOffset(value => value + pageSize)}>下一页</Button>
      </div>
    </div>
  </fieldset>;
}
