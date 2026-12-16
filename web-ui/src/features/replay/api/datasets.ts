import { api,tenantHeaders } from "@/api/client";

export type DatasetPurpose = "historical_regression" | "candidate_source";

export interface SessionDataset {
  dataset_id: string;
  revision?: number;
  name: string;
  description: string;
  case_count: number;
  archived_case_count?: number;
  created_at: string;
  updated_at: string;
  purpose?: DatasetPurpose;
  source_kind?: string;
  source?: { kind?: string; candidate_id?: string; revision?: number; filters?: Record<string, string>;
    missing?: Array<{ session_id?: string; native_session_id?: string; reason: string }>;
    duplicate_sources?: Array<{ native_session_id?: string; source_case_id: string; representative_case_id: string }>;
    linked_regressions?: Array<{ dataset_id: string; dataset_name: string; revision: number; case_id: string }>;
    superseded_by?: string[]; };
}
export interface DatasetCase {
  case_id: string;
  query: string;
  skill_ids: string[];
  checks: Array<{ id: string; kind: "output" | "trajectory"; text: string; polarity?: "must_not";
    evidence_mode?: "text" | "artifact" | "image" | "video" | "audio" | "audio_video" }>;
  materials: Array<Record<string, unknown>>;
  provenance: {
    session_id?: string;
    trace_id?: string;
    timestamp?: string;
    ingested_at?: string;
    session_snapshot?: Record<string, any>;
  };
  replay: { progressive_disclosure: { batch_size?: number } };
  metadata: {
    title?: string;
    used_skills?: string[];
    user_alias?: string;
    judge?: { overall_score?: number };
  };
}
export interface CaseAttachment {
  index: number | null;
  name: string | null;
  kind: "image" | "video" | "audio" | "file";
  available: boolean;
  source_turn?: number;
  size?: number;
  sha256?: string;
}
export interface CaseSummary extends Pick<DatasetCase, "case_id" | "query" | "checks" | "skill_ids" | "metadata"> {
  provenance: Pick<DatasetCase["provenance"], "session_id" | "trace_id">;
  dataset_revision?: number;
  has_session_snapshot: boolean;
  attachments: CaseAttachment[];
}
export interface CaseTurn { turn: number; prompt_text: string; response_text: string }
export interface CaseTranscript {
  turns: CaseTurn[];
  next_cursor: string | null;
  original_attachments?: CaseAttachment[];
}
export function caseViewPath(path: string, view: "summary" | "transcript" | "material" | "original_material",
  revision?: number, detail?: { cursor: string } | { index: number }) {
  const query = new URLSearchParams({ view });
  if (revision != null) query.set("revision", String(revision));
  if (detail && "cursor" in detail) query.set("cursor", detail.cursor);
  if (detail && "index" in detail) query.set("index", String(detail.index));
  return `${path}?${query}`;
}
export interface DatasetDetail extends SessionDataset {
  archived_cases?: Array<{ case_id: string; reason: string; archived_at: string }>;
  cases: DatasetCase[];
  total: number;
}
interface BatchCase {
  case_id: string;
  session_id: string;
  trace_id: string;
  query: string;
  status: string;
  success: boolean | null;
  replay_trace_id?: string;
  error?: string;
}
export interface DatasetRun {
  run_id: string;
  dataset_id: string;
  status: string;
  total: number;
  completed: number;
  succeeded: number;
  failed: number;
  unassessed?: number;
  skipped: number;
  created_at: string;
  finished_at: string;
  error?: string;
  cases?: BatchCase[];
}
export const datasetPath = (id: string) => `/api/datasets/${encodeURIComponent(id)}`;
const candidateSourceKinds = new Set(["candidate_source", "candidate_change_source", "evolution", "manual_evolution"]);
export function datasetPurpose(item: { purpose?: DatasetPurpose; source_kind?: string; source?: { kind?: string } }): DatasetPurpose {
  return item.purpose ?? (candidateSourceKinds.has(item.source?.kind ?? item.source_kind ?? "")
    ? "candidate_source" : "historical_regression");
}

type DirectoryPage = { datasets: SessionDataset[]; total: number; incomplete?: boolean };
const COMPAT_LIMIT = 40;

// Older API instances ignore the purpose query, and only include source in the
// detail response. Bound the fallback and never guess a purpose from a name.
export async function listDatasetDirectory(purpose: DatasetPurpose, search: string, limit: number, offset: number, signal: AbortSignal): Promise<DirectoryPage> {
  const read = (start: number, size: number) => api<DirectoryPage>(`/api/datasets?${new URLSearchParams({
    search, purpose, limit: String(size), offset: String(start),
  })}`, { signal });
  const page = await read(offset, limit);
  if (!page.datasets.length || page.datasets.every(row => row.purpose != null || "source_kind" in row)) return page;

  const first = offset === 0 ? page : await read(0, limit);
  const remaining = Math.min(first.total, COMPAT_LIMIT) - first.datasets.length;
  const scan = remaining > 0
    ? [...first.datasets, ...(await read(first.datasets.length, remaining)).datasets]
    : first.datasets;
  const classified: SessionDataset[] = [];
  let incomplete = first.total > scan.length;
  for (let i = 0; i < scan.length; i += 4) {
    signal.throwIfAborted();
    const batch = await Promise.allSettled(scan.slice(i, i + 4).map(async row => {
      const data = await api<Pick<SessionDataset, "source" | "purpose">>(`${datasetPath(row.dataset_id)}?limit=1`, { signal });
      return { ...row, source: data.source, source_kind: data.source?.kind, purpose: datasetPurpose(data) };
    }));
    signal.throwIfAborted();
    for (const item of batch) {
      if (item.status === "rejected") incomplete = true;
      else if (item.value.purpose === purpose && !item.value.source?.superseded_by?.length) classified.push(item.value);
    }
  }
  return { datasets: classified.slice(offset, offset + limit), total: classified.length, incomplete };
}

export const isActiveRun = (status: string) => ["queued", "running", "retry_wait", "waiting_external", "reconciling"].includes(status);
export const jsonBody = (body: unknown, method = "POST"): RequestInit => ({
  method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});
export async function downloadDataset(dataset: SessionDataset) {
  const path = `${datasetPath(dataset.dataset_id)}/export`;
  const response = await fetch(path, { headers: tenantHeaders(path), signal: AbortSignal.timeout(120000) });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(data.detail || `导出失败（${response.status}）`);
  }
  saveBlob(await response.blob(), `${dataset.name.replace(/[\\/:*?"<>|]/g, "_")}.zip`);
}
export async function fetchCaseAttachment(path: string, signal: AbortSignal) {
  const timeout = AbortSignal.timeout(60_000);
  const combined = AbortSignal.any([signal, timeout]);
  try {
    const response = await fetch(path, { headers: tenantHeaders(path), signal: combined });
    if (!response.ok) throw new Error(response.status === 404 ? "附件内容不可用。" : `附件加载失败（${response.status}）。`);
    return await response.blob();
  } catch (error) {
    if (timeout.aborted && combined.reason === timeout.reason) throw new Error("附件加载超时，请重试。");
    throw error;
  }
}
function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export { api };
