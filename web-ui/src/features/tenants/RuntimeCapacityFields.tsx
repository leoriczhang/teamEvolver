import { Input } from "@/components/ui/input";
import { type TenantRuntimeConfig } from "./api/client";

const fields: [keyof TenantRuntimeConfig, string, string][] = [
  ["collection_concurrency", "采集与 MA 同步", "数据源拉取和 MA 连接操作"],
  ["ingestion_concurrency", "入库各阶段并发", "标准化、拆分、归档分别计算"],
  ["analysis_concurrency", "Session 分析", "同时执行的会话分析任务"],
  ["evolution_concurrency", "进化任务并发", "技能进化和迁移任务"],
  ["evolution_parallel_groups", "进化分组并发", "一次进化中同时处理的 Skill 分组数"],
  ["evolution_stage_timeout_seconds", "进化阶段时限（秒）", "适用于证据提取、候选规划和用例合成"],
  ["experience_concurrency", "经验提炼", "同时执行的经验提炼任务"],
  ["replay_concurrency", "验证与回放", "候选验证、Dataset 和 Replay"],
  ["background_concurrency", "其他后台任务", "Memory、资料编译和索引维护"],
  ["llm_max_concurrency", "模型并发", "本租户同时进行的模型请求"],
  ["llm_queue_capacity", "模型队列容量", "含正在执行的请求，队列满时返回重试"],
  ["llm_request_timeout_seconds", "模型请求时限（秒）", "每个模型含排队、响应和重试"],
  ["llm_rpm", "模型请求预算（RPM）", "当前 Worker 中，按模型、端点与凭据分别计算每分钟请求"],
  ["llm_tpm", "模型 Token 预算（TPM）", "文本输入估算加请求的最大输出，不等于供应商计费"],
];

export function validRuntimeCapacity(value: TenantRuntimeConfig) {
  const { llm_queue_capacity: queue, llm_max_concurrency: concurrency } = value;
  return fields.every(([key]) => {
    const limit = value[key];
    return limit == null || (Number.isSafeInteger(limit) && limit > 0);
  }) && (queue == null || concurrency == null || queue >= concurrency);
}

export function RuntimeCapacityFields({ value, onChange }: {
  value: TenantRuntimeConfig;
  onChange: (value: TenantRuntimeConfig) => void;
}) {
  return (
    <section>
      <div className="mb-1 text-[13px] font-bold">租户执行限制</div>
      <p className="mb-3 text-xs leading-relaxed text-muted-foreground">
        留空表示不限。后台任务和模型的并发约 5 秒内生效，已开始的任务继续执行。进化分组设置从下次进化起生效。
      </p>
      <div className="grid gap-3 sm:grid-cols-2">
        {fields.map(([key, label, hint]) => (
          <label key={key} className="block rounded-lg border border-border bg-surface-subtle p-3">
            <span className="mb-1.5 block text-xs font-semibold">{label}</span>
            <Input type="number" min="1" step="1" placeholder="不限" value={value[key] ?? ""}
              onChange={(event) => onChange({ ...value, [key]: event.target.value === "" ? null : Number(event.target.value) })} />
            <span className="mt-1.5 block text-[11px] leading-relaxed text-muted-foreground">{hint}</span>
          </label>
        ))}
      </div>
    </section>
  );
}
