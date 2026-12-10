import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import { Panel } from "@/components/common";
import { Button } from "@/components/ui/button";
import { followMAJob, maConnection, maConnections, saveConnection, type MAConnection } from "@/features/ma/api/client";
import ReplayResources from "@/features/ma/ReplayResources";
import type { ReplayAdapterInfo } from "@/features/replay/api/client";
import EvolutionPolicy from "./EvolutionPolicy";
import ReplayModelSelect from "./ReplayModelSelect";

const adapterPath = "/api/replay-adapter";
const selectClass = "h-9 w-full max-w-md rounded-md border border-border bg-background px-2 text-sm";
const errorText = (error: unknown) => error instanceof Error ? error.message : "请求失败";

function ReplayAdapter() {
  const [info, setInfo] = useState<ReplayAdapterInfo>();
  const [file, setFile] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const result = await api<ReplayAdapterInfo>(adapterPath, { signal });
      if (!signal?.aborted) { setInfo(result); setFile(result.file || ""); setError(""); }
    } catch (reason) { if (!signal?.aborted) setError(errorText(reason)); }
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);
  async function save() {
    setBusy(true); setMessage(""); setError("");
    try {
      await api(adapterPath, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ file }) });
      await load();
      setMessage("回放适配器配置已保存。");
    } catch (reason) { setError(errorText(reason)); }
    finally { setBusy(false); }
  }
  return <Panel title="通用 Agent 回放">
    <div className="space-y-3 p-4 text-sm">
      <p className="text-muted-foreground">为当前租户选择已经部署的执行适配器。</p>
      <div className="flex flex-wrap gap-2">
        <select className={selectClass} aria-label="Replay 适配器" value={file} onChange={event => setFile(event.target.value)} disabled={!info || busy}>
          <option value="">未绑定</option>
          {info?.file && !info.available.some(item => item.file === info.file) && <option value={info.file}>{info.file}（不可用）</option>}
          {info?.available.map(item => <option key={item.file} value={item.file} disabled={!item.enabled}>{item.label || item.file}</option>)}
        </select>
        <Button disabled={!info || busy || file === (info.file || "")} onClick={() => void save()}>保存适配器</Button>
      </div>
      {message && <p role="status">{message}</p>}
      {error && <div role="alert" className="flex items-center gap-2 text-destructive">
        {error}<Button size="sm" variant="outline" onClick={() => void load()}>重试读取</Button>
      </div>}
    </div>
  </Panel>;
}

function MAReplay() {
  const [connections, setConnections] = useState<MAConnection[]>([]);
  const [selected, setSelected] = useState(() => new URLSearchParams(window.location.search).get("connection_id") || "");
  const [detail, setDetail] = useState<MAConnection>();
  const [next, setNext] = useState("");
  const [error, setError] = useState("");
  const [progress, setProgress] = useState("");
  const [loadingList, setLoadingList] = useState(false);
  const [busy, setBusy] = useState(false);
  const action = useRef<AbortController | null>(null);
  const load = useCallback(async (after = "", signal?: AbortSignal) => {
    setLoadingList(true); setError("");
    try {
      const result = await maConnections(after, signal);
      if (signal?.aborted) return;
      const items = result.connections || [];
      setConnections(previous => after ? [...previous, ...items] : items);
      setSelected(previous => previous || items[0]?.connection_id || "");
      setNext(result.next_after || "");
    } catch (reason) { if (!signal?.aborted) setError(errorText(reason)); }
    finally { if (!signal?.aborted) setLoadingList(false); }
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    void load("", controller.signal);
    return () => { controller.abort(); action.current?.abort(); };
  }, [load]);

  useEffect(() => {
    setDetail(undefined); setProgress("");
    if (!selected) return;
    let current = true;
    maConnection(selected).then(
      result => { if (current) setDetail(result); },
      reason => { if (current) setError(errorText(reason)); },
    );
    return () => { current = false; };
  }, [selected]);

  async function update(fields: Record<string, unknown>) {
    if (!detail || detail.connection_id !== selected || busy) return;
    const controller = new AbortController();
    action.current = controller;
    setBusy(true); setError(""); setProgress("");
    try {
      const result = await saveConnection({
        expected_revision: detail.revision, ...fields,
      }, selected);
      if (controller.signal.aborted) return;
      if ("job_id" in result) {
        setProgress("已保存，正在准备回放资源…");
        await followMAJob(result, controller.signal, () => {});
      }
      if (!controller.signal.aborted) {
        setDetail("job_id" in result ? await maConnection(selected) : result);
        setProgress("已回读连接配置。");
      }
    } catch (reason) {
      if (!controller.signal.aborted) {
        setError(errorText(reason)); setProgress("");
        const current = await maConnection(selected).catch(() => undefined);
        if (current && !controller.signal.aborted) setDetail(current);
      }
    } finally { if (!controller.signal.aborted) setBusy(false); }
  }
  const current = detail?.connection_id === selected ? detail : undefined;
  return <Panel title="MA 隔离回放">
    <div className="space-y-3 p-4 text-sm">
      <p className="text-muted-foreground">每条 MA 连接独立配置。配置就绪后，实际能否回放以用例运行结果为准。</p>
      {connections.length > 0 ? <div className="flex flex-wrap gap-2">
        <select className={selectClass} aria-label="回放的 MA 连接" value={selected} disabled={busy} onChange={event => {
          setError(""); setSelected(event.target.value);
        }}>
          {selected && !connections.some(item => item.connection_id === selected) &&
            <option value={selected}>{current?.config.display_name || selected}</option>}
          {connections.map(item => <option key={item.connection_id} value={item.connection_id}>{item.config.display_name}</option>)}
        </select>
        {next && <Button variant="outline" disabled={loadingList || busy} onClick={() => void load(next)}>更多连接</Button>}
      </div> : !error && <p role="status" className="text-muted-foreground">{loadingList ? "正在读取 MA 连接…" : "当前租户没有 MA 连接。"}</p>}
      {current && <label className="flex items-center gap-2">
        <input type="checkbox" disabled={busy} checked={current.config.replay_enabled}
          onChange={() => void update({ replay_enabled: !current.config.replay_enabled })} />启用隔离 MA True Replay
      </label>}
      {current?.config.replay_enabled && <ReplayResources connection={current} />}
      {current && <ReplayModelSelect key={current.connection_id} connection={current}
        busy={busy} save={model => void update({ replay_model_id: model })} />}
      {progress && <p role="status">{progress}</p>}
      {error && <div role="alert" className="flex flex-wrap items-center gap-2 text-destructive">
        {error}<Button size="sm" variant="outline" disabled={busy || loadingList} onClick={() => {
          if (selected) {
            setError("");
            void maConnection(selected).then(setDetail, reason => setError(errorText(reason)));
          } else void load();
        }}>重试读取</Button>
      </div>}
    </div>
  </Panel>;
}

export default function ReplaySettings() {
  return <div className="mx-auto max-w-[1100px] space-y-5 p-5">
    <ReplayAdapter />
    <MAReplay />
    <EvolutionPolicy section="validation" />
  </div>;
}
