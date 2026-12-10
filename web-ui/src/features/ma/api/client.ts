import { api, tenantHeaders } from "@/api/client";
import { createRequestId } from "@/lib/requestId";

export type MAConfig = {
  display_name: string; entry_agent_id: string; environment_id: string; default_user_id: string;
  ma_base_url: string; team_evolver_url: string; user_tag_prefix: string;
  poll_interval_seconds: number; sync_interval_seconds: number;
  vault_ids: string[]; replay_enabled: boolean; replay_environment_id: string; replay_vault_ids: string[];
  replay_isolation?: Record<string, boolean>; runtime_binding: Record<string, unknown>;
  ma_credential_configured: boolean; tenant_credential_configured: boolean; enabled?: boolean;
  prompt_evolution_enabled?: boolean;
  replay_model_id?: string;
};
export type MAConnection = {
  connection_id: string; revision: number; enabled: boolean; status: string; config: MAConfig;
  detail: { error?: string; agent_count?: number; managed_skill_count?: number;
    replay_capability?: { supported: boolean; reason?: string; assessment?: "configuration_only";
      custom_tool_names?: string[] }; waiting?: string[];
    replay_resources?: { status: string; environment_id?: string; vault_ids?: string[];
      missing_credentials?: string[]; reason?: string } };
  last_collected_at?: string; last_synced_at?: string;
  sessions?: { session_id: string; record: { business_time?: string; last_pulled_at?: string;
    user_id?: string; status?: string; job_id?: string } }[];
};
export type MAResource = {
  kind: "agent" | "skill"; logical_name: string; revision: number;
  record: { id?: string; name?: string; version?: string; source_version?: string; team_version?: number;
    tree_sha256?: string; agents?: string[]; desired_agents?: string[]; status?: string; drift?: string;
    latest_version?: string; bound_version?: string | null; bound_versions?: Record<string, string>; deleted?: boolean };
};
export type MARelease = {
  release_id: string; status: string; created_at: string; applied_at?: string;
  record: { entry_agent_version?: string; environment_id?: string; manifest_hash?: string;
    environment_alias?: string; environment_name?: string; runtime_tree_sha256?: string; error?: string; drift?: string };
};
export type MATarget = { status: string; accepted: boolean; connection_revision?: number; binding_hash?: string };
export type MAJob = { job_id: string; status_url: string; connection?: MAConnection };
export type MAPromptActivity = {
  job_id: string; created_at: string; status: string; error_code?: string;
  mode?: "evolve" | "normalize";
  result?: { status?: string; summary?: string; published_version?: string; base_version?: string;
    publisher?: string; content_source?: string; validation_status?: string; error_code?: string;
    selected_changes?: number };
};
export type MAPromptBaseline = { id: string; version: string; sha256: string; system: string };
export type MAPromptChange = {
  id: string; before: string; after: string; reason: string; start: number; end: number;
  sources: { job_id: string; mode: string; base_version?: string | null }[];
  evidence: { session_id: string; quote: string }[];
};
export type MAPromptGroup = {
  start: number; end: number; first_line: number; last_line: number; edits: MAPromptChange[];
};
export type MAPromptWorkspace = {
  baseline: MAPromptBaseline; groups: MAPromptGroup[]; normalization_template: string;
  generation: MAPromptActivity | null; publications: MAPromptActivity[];
};
export type MAPromptRelease = {
  base_version: string; base_sha256: string; selected_changes: string[];
  manual_system: string | null; reviewed_system: string;
};

const root = "/api/ma/connections";
const path = (id: string) => `${root}/${encodeURIComponent(id)}`;
export const maConnections = (after = "", signal?: AbortSignal) =>
  api<{ connections: MAConnection[]; next_after?: string }>(
    after ? `${root}?after=${encodeURIComponent(after)}` : root, { signal });
export const maConnection = (id: string) => api<MAConnection>(path(id));
export const maReplayModels = (id: string, signal: AbortSignal) =>
  api<{ models: string[] }>(`${path(id)}/replay-models`, { signal });
export async function maResources(id: string) {
  const resources: MAResource[] = [];
  for (const kind of ["agent", "skill"]) {
    let after = "";
    for (let page = 0; page < 20; page++) {
      const result = await api<{ resources: MAResource[]; next_after?: string }>(
        `${path(id)}/resources?kind=${kind}&after=${encodeURIComponent(after)}`);
      resources.push(...result.resources);
      if (!result.next_after) break;
      after = result.next_after;
      if (page === 19) throw new Error("资源列表超出分页限制");
    }
  }
  return { resources };
}
export const maReleases = (id: string) => api<{ releases: MARelease[] }>(`${path(id)}/releases`);
export const maPromptWorkspace = (id: string, signal?: AbortSignal) =>
  api<MAPromptWorkspace>(`${path(id)}/prompt-evolution/workspace`, { signal });
export const publishMAPromptWorkspace = (id: string, body: MAPromptRelease) =>
  api<MAJob>(`${path(id)}/prompt-evolution/publish`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
export const saveConnection = (body: Record<string, unknown>, id?: string) =>
  api<MAJob | MAConnection>(id ? path(id) : root, {
    method: id ? "PUT" : "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": createRequestId() },
    body: JSON.stringify(body),
  });
export const saveTargets = (id: string, name: string, revision: number, agents: string[]) =>
  api<MAJob | { saved: true }>(`${path(id)}/resources/${encodeURIComponent(name)}/bindings`, {
    method: "PUT", headers: { "Content-Type": "application/json", "Idempotency-Key": createRequestId() },
    body: JSON.stringify({ expected_revision: revision, agent_ids: agents }),
  });

export async function startMAJob(id: string, kind: "discover" | "collect" | "reconcile" | "prompt-evolution",
  body: Record<string, unknown> = {}): Promise<MAJob> {
  return api<MAJob>(`${path(id)}/${kind}`, {
    method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": createRequestId() },
    body: JSON.stringify(body),
  });
}

export async function followMAJob(job: MAJob, signal: AbortSignal, onStatus: (status: string) => void) {
  if (job.status_url !== `/api/jobs/${job.job_id}`) throw new Error("后台任务地址无效");
  const headers = tenantHeaders(job.status_url);
  for (let poll = 0; poll < 900 && !signal.aborted; poll++) {
    const current = await api<{ status: string; error_code?: string }>(job.status_url, { headers, signal });
    onStatus(current.status);
    if (["failed", "cancelled"].includes(current.status)) throw new Error(current.error_code || current.status);
    if (current.status === "succeeded") return;
    if (current.status === "reconciling") throw new Error("远端结果正在核对，请在同步记录查看");
    await new Promise<void>(resolve => {
      const finish = () => { clearTimeout(timer); signal.removeEventListener("abort", finish); resolve(); };
      const timer = setTimeout(finish, 2000);
      signal.addEventListener("abort", finish, { once: true });
    });
  }
  if (!signal.aborted) throw new Error("任务仍在后台执行，请稍后刷新");
}
