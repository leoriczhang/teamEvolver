import { useEffect, useState } from "react";
import { api } from "@/api/client";
import { Button } from "@/components/ui/button";
import { toastErr } from "@/lib/toast";

type Preview = { eligible: number; batch: number; limit: number; remaining: number; mode: string; active_job_id?: string };

export default function EvolutionBatch({ active, revision }: { active: boolean; revision: number }) {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [reload, setReload] = useState(0);
  const [job, setJob] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    setPreview(null);
    setError("");
    api<Preview>("/api/skill-evolution/preview", { signal: controller.signal }).then(data => {
      if (controller.signal.aborted) return;
      setPreview(data);
      if (data.active_job_id) setJob(data.active_job_id);
    }).catch(() => {
      if (!controller.signal.aborted) setError("未能读取待处理会话数量。");
    });
    return () => controller.abort();
  }, [active, revision, reload]);

  useEffect(() => {
    if (!active || !job) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function check() {
      try {
        const { status } = await api<{ status: string }>(`/api/jobs/${encodeURIComponent(job)}`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        if (["succeeded", "failed", "cancelled"].includes(status)) {
          setNotice(status === "succeeded" ? "上一轮已完成。结果可在「运行总览 → 进化审计」查看。" :
            "上一轮未完成，请在「运行总览 → 进化审计」查看原因。");
          setPreview(null);
          setJob("");
          setReload(v => v + 1);
          return;
        }
        setNotice("本轮已提交，正在等待结果。完成后会重新统计剩余会话。");
      } catch {
        if (controller.signal.aborted) return;
        setNotice("暂时无法读取任务状态，正在重试。可在「运行总览 → 进化审计」查看。");
      }
      timer = setTimeout(check, 5000);
    }
    void check();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [active, job]);

  async function trigger() {
    if (!preview?.batch || sending || job) return;
    setSending(true);
    try {
      const accepted = await api<{ job_id: string }>("/api/skill-evolution/trigger", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      setJob(accepted.job_id);
      setNotice("本轮已提交，完成后会重新统计剩余会话。");
    } catch (e) { toastErr("触发进化失败", e instanceof Error ? e.message : "请刷新后重试"); }
    finally { setSending(false); }
  }

  return <section aria-label="本轮会话预览" className="mb-4 rounded-md border bg-muted/30 px-4 py-3">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div aria-live="polite" className="space-y-1 text-sm">
        {job && <p>{notice || "当前租户已有一轮进化任务。"} <code className="text-xs">{job}</code></p>}
        {!job && notice && <p className="text-muted-foreground">{notice}</p>}
        {!job && (preview ? <>
          <p><strong>当前待处理 {preview.eligible} 条</strong> · 本轮预计处理 {preview.batch} 条 · 每轮上限 {preview.limit} 条</p>
          <p className="text-xs text-muted-foreground">{preview.eligible === 0
            ? "暂无符合条件的会话。新会话分析归档后，可刷新数量。"
            : `按入库时间从早到晚选取。预计本轮后剩余 ${preview.remaining} 条。`}
            {preview.mode === "automatic" ? " 自动模式会在满足条件时调度下一轮。" :
              " 手动模式每次只跑一轮；如有剩余，请在完成后再次点击「立即进化」。"}
          </p>
        </> : <p>{error || "正在统计待处理会话…"}</p>)}
      </div>
      <div className="flex gap-2">
        {!job && <Button size="sm" variant="ghost" onClick={() => setReload(v => v + 1)}>刷新数量</Button>}
        <Button size="sm" onClick={trigger} disabled={!preview?.batch || sending || !!job}>
          {job ? "本轮进行中" : sending ? "提交中…" : "立即进化"}
        </Button>
      </div>
    </div>
  </section>;
}
