import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { maReplayModels, type MAConnection } from "@/features/ma/api/client";

export default function ReplayModelSelect({ connection, busy, save }: {
  connection: MAConnection; busy: boolean; save: (model: string) => void;
}) {
  const saved = connection.config.replay_model_id || "";
  const [model, setModel] = useState(saved);
  const [models, setModels] = useState<string[]>();
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setModels(undefined); setError(""); setModel(saved);
    maReplayModels(connection.connection_id, controller.signal).then(result => {
      if (!controller.signal.aborted) setModels(result.models);
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "模型清单读取失败");
    });
    return () => controller.abort();
  }, [connection.connection_id, saved, refresh]);
  return <div className="space-y-2">
    <label className="block">入口 Agent 回放模型
      <select className="mt-1 block h-9 w-full max-w-md rounded-md border border-border bg-background px-2"
        value={model} disabled={busy} onChange={event => setModel(event.target.value)}>
        <option value="">沿用每条来源 Session 的模型</option>
        {saved && !models?.includes(saved) && <option disabled value={saved}>{saved}（已保存）</option>}
        {models?.map(id => <option key={id} value={id}>{id}</option>)}
      </select>
    </label>
    <p className="text-muted-foreground">使用当前连接的 MA Key 读取模型。选择仅作用于新的隔离回放；历史基线和评分模型保持原样。</p>
    {error ? <p role="alert">{error}</p> : !models ? <p role="status">正在读取模型清单…</p>
      : !models.length && <p role="status">当前 Key 的目录中没有平台列为 MA 主模型的版本。</p>}
    <div className="flex gap-2">
      <Button disabled={busy || model === saved} onClick={() => save(model)}>保存回放模型</Button>
      <Button variant="outline" disabled={busy} onClick={() => setRefresh(value => value + 1)}>刷新模型清单</Button>
    </div>
  </div>;
}
