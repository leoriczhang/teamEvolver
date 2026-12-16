// @vitest-environment jsdom
import { api } from "@/api/client";
import DatasetsView from "@/features/replay/DatasetsView";
import DatasetSelectionDialog from "@/features/replay/datasets/DatasetSelectionDialog";
import "@testing-library/jest-dom/vitest";
import { cleanup,fireEvent,render,screen,waitFor,within } from "@testing-library/react";
import { afterEach,beforeEach,describe,expect,it,vi } from "vitest";

vi.mock("@/api/client", () => ({ api: vi.fn(), tenantHeaders: () => new Headers() }));
vi.mock("@/lib/toast", () => ({ toastOk: vi.fn(), toastErr: vi.fn() }));
const dataset = { dataset_id: "ds_test", purpose: "historical_regression", name: "测试数据集", description: "失败案例", case_count: 1, created_at: "2026-09-18T10:00:00Z" };
const datasetCase = {
  case_id: "case_test",
  query: "整理客户报告",
  skill_ids: [],
  checks: [{ id: "R01", kind: "output", text: "生成报告" }],
  materials: [],
  provenance: {
    session_id: "session_test",
    trace_id: "trace_original",
    timestamp: "2026-09-15T01:00:00Z",
    ingested_at: "2026-09-18T01:00:00Z",
  },
  replay: { progressive_disclosure: { batch_size: 4 } },
  metadata: {},
};
const batch = { run_id: "batch_test", dataset_id: "ds_test", status: "completed", total: 1, completed: 1, succeeded: 0, failed: 1, skipped: 0, created_at: "2026-09-18T10:00:00Z", cases: [{ case_id: datasetCase.case_id, session_id: "session_test", trace_id: "trace_original", query: datasetCase.query, status: "completed", success: false, replay_trace_id: "replay_test" }] };

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState({}, "", "/");
  vi.mocked(api).mockImplementation(async (path: string) => {
    if (path === "/api/datasets/ds_test/runs/batch_test/results/case_test") return { ok: true, completed: false, final_response: "未能生成报告", checklist_report: { judge: "model", all_satisfied: false } };
    if (path.startsWith("/api/datasets/ds_test/runs/batch_test")) return batch;
    if (path.startsWith("/api/datasets/ds_test/runs?")) return { runs: [batch], total: 1 };
    if (path.startsWith("/api/datasets/ds_test?")) return { ...dataset, cases: [datasetCase], total: 1 };
    if (path.startsWith("/api/datasets?")) return path.includes("purpose=candidate_source")
      ? { datasets: [], total: 0 } : { datasets: [dataset], total: 1 };
    return {};
  });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("dataset console", () => {
  it("separates historical regression from automatic candidate source datasets and shows missing evidence", async () => {
    const source = { ...dataset, dataset_id: "source_r3", purpose: "candidate_source", name: "生成镜头 · 候选来源 r3", source_kind: "candidate_source",
      source: { kind: "candidate_source", candidate_id: "draft:video", revision: 3, missing: [{ reason: "requires_materials" }] } };
    const original = vi.mocked(api).getMockImplementation()!;
    vi.mocked(api).mockImplementation(async (path, options) => {
      if (path.startsWith("/api/datasets?") && path.includes("purpose=candidate_source")) return { datasets: [source], total: 1 };
      if (path.startsWith("/api/datasets/source_r3?")) return { ...source, cases: [datasetCase], total: 1 };
      return original(path, options);
    });
    render(<DatasetsView active />);
    await screen.findByRole("heading", { name: "测试数据集" });
    const upper = screen.getByRole("region", { name: "候选来源数据集" });
    const lower = screen.getByRole("region", { name: "历史回归数据集" });
    expect(upper.compareDocumentPosition(lower) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(await within(upper).findByRole("button", { name: source.name }));
    expect(await screen.findByRole("heading", { name: source.name })).toBeVisible();
    expect(screen.getByText(/原始材料或共享工作区输入无法核实/)).toBeVisible();
    expect(screen.getByRole("link", { name: "前往候选评审" })).toHaveAttribute("href",
      "?view=candidates&candidate=draft%3Avideo");
    expect(screen.queryByRole("button", { name: "批量重回放" })).not.toBeInTheDocument();
    expect(within(lower).getByRole("button", { name: "测试数据集" })).toBeVisible();
    expect(within(upper).queryByRole("button", { name: "测试数据集" })).not.toBeInTheDocument();
  });

  it("uses stored source metadata to separate legacy lists that ignore purpose", async () => {
    const { purpose: _purpose, ...legacy } = dataset;
    const candidate = { ...legacy, dataset_id: "legacy-candidate", name: "旧来源快照" };
    const original = vi.mocked(api).getMockImplementation()!;
    vi.mocked(api).mockImplementation(async (path, options) => {
      if (path.startsWith("/api/datasets?")) return { datasets: [legacy, candidate], total: 2 };
      if (path.startsWith("/api/datasets/legacy-candidate?")) {
        return { ...candidate, source: { kind: "candidate_change_source" }, cases: [], total: 0 };
      }
      return original(path, options);
    });
    render(<DatasetsView active />);
    const candidates = within(screen.getByRole("region", { name: "候选来源数据集" }));
    const history = within(screen.getByRole("region", { name: "历史回归数据集" }));
    expect(await candidates.findByRole("button", { name: candidate.name })).toBeVisible();
    expect(await history.findByRole("button", { name: legacy.name })).toBeVisible();
    expect(history.queryByRole("button", { name: candidate.name })).not.toBeInTheDocument();
    expect(candidates.queryByRole("button", { name: legacy.name })).not.toBeInTheDocument();
  });

  it("shows an unavailable state instead of loading forever when a dataset link returns 404", async () => {
    window.history.replaceState(null, "", "/?view=datasets&dataset=missing");
    vi.mocked(api).mockRejectedValue(Object.assign(new Error("Dataset not found"), { status: 404 }));
    render(<DatasetsView active />);
    expect(await screen.findByRole("heading", { name: "数据集不可用" })).toBeInTheDocument();
    expect(screen.queryByText("加载 Case 中…")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "批量重回放验证" })).not.toBeInTheDocument();
    expect(vi.mocked(api).mock.calls.some(([path]) => path.includes("/runs"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "返回数据集列表" }));
    await waitFor(() => expect(new URLSearchParams(window.location.search).has("dataset")).toBe(false));
  });
  it("retries a failed detail link and then loads its Cases and replay history", async () => {
    window.history.replaceState(null, "", "/?view=datasets&dataset=ds_test");
    const original = vi.mocked(api).getMockImplementation()!;
    let first = true;
    vi.mocked(api).mockImplementation(async (path, options) => {
      if (path.startsWith("/api/datasets/ds_test?") && first) {
        first = false;
        throw Object.assign(new Error("Dataset not found"), { status: 404 });
      }
      return original(path, options);
    });
    render(<DatasetsView active />);
    await screen.findByRole("heading", { name: "数据集不可用" });
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    expect(await screen.findByRole("heading", { name: "测试数据集" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "整理客户报告" })).toBeInTheDocument();
    expect(await screen.findByText("未通过")).toBeInTheDocument();
  });
  it("opens the saved collection and distinguishes completed execution from passing Checklist", async () => {
    render(<DatasetsView active />);
    fireEvent.click(await screen.findByRole("button", { name: "测试数据集" }));
    expect(await screen.findByRole("button", { name: "导出 ZIP" })).toBeEnabled();
    expect(await screen.findByText("未通过")).toBeInTheDocument();
    expect(screen.getAllByText("完成").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "结果" }));
    expect(await screen.findByText("未能生成报告")).toBeInTheDocument();
    expect(screen.getByText("Checklist 未通过")).toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).get("dataset")).toBe("ds_test");
  });
  it("opens a large Case with image and video attachments and only the visible conversation", async () => {
    const original = vi.mocked(api).getMockImplementation()!;
    const casePath = "/api/datasets/ds_test/cases/case_test";
    const createBlobUrl = vi.fn().mockReturnValueOnce("blob:floor-plan").mockReturnValueOnce("blob:video");
    const revokeBlobUrl = vi.fn();
    vi.stubGlobal("URL", class extends URL {
      static createObjectURL = createBlobUrl;
      static revokeObjectURL = revokeBlobUrl;
    });
    const fetchAttachment = vi.fn(async () => new Response("mock media bytes"));
    vi.stubGlobal("fetch", fetchAttachment);
    const attachments = [
      { index: 0, name: "户型图.jpg", kind: "image", source_turn: 1, available: true, sha256: "same" },
      { index: 1, name: "参考视频.mp4", kind: "video", source_turn: 1, available: true },
    ];
    vi.mocked(api).mockImplementation(async (path, options) => {
      if (path === `${casePath}?view=summary`) return {
        ...datasetCase, has_session_snapshot: true, dataset_revision: 7, attachments,
      };
      if (path === `${casePath}?view=transcript&revision=7`) return {
        turns: [{ turn: 1, prompt_text: "原始对话输入", response_text: "原始对话" }], next_cursor: "0:8",
        original_attachments: [attachments[0], { index: null, name: "缺失图.png", kind: "image", available: false }],
      };
      if (path === `${casePath}?view=transcript&revision=7&cursor=0%3A8`) return {
        turns: [{ turn: 1, prompt_text: "", response_text: "回复续文" },
          { turn: 2, prompt_text: "下一轮输入", response_text: "第二轮回答" }], next_cursor: null,
      };
      return original(path, options);
    });
    render(<DatasetsView active />);
    fireEvent.click(await screen.findByRole("button", { name: "查看 Case session_test" }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(await dialog.findByDisplayValue("整理客户报告")).toBeVisible();
    expect(dialog.getByDisplayValue("生成报告")).toBeVisible();
    expect(await dialog.findByRole("img", { name: "户型图.jpg" })).toHaveAttribute("src", "blob:floor-plan");
    expect(dialog.getAllByText("户型图.jpg")).toHaveLength(1);
    expect(await dialog.findByText("只有附件记录，原文件不可预览。")).toBeVisible();
    expect(await dialog.findByText("原始对话输入")).toBeVisible();
    expect(dialog.queryByText(/完整 JSON|原始 Session 快照/)).not.toBeInTheDocument();
    expect(fetchAttachment).toHaveBeenCalledTimes(1);
    fireEvent.click(dialog.getByRole("button", { name: "加载 参考视频.mp4" }));
    expect(await dialog.findByLabelText("参考视频.mp4", { selector: "video" })).toHaveAttribute("controls");
    expect(fetchAttachment).toHaveBeenNthCalledWith(2, `${casePath}?view=material&revision=7&index=1`, expect.anything());
    fireEvent.click(dialog.getByRole("button", { name: "加载后续对话" }));
    expect(await dialog.findByText("原始对话回复续文")).toBeVisible();
    expect(dialog.getByText("第二轮回答")).toBeVisible();
    expect(dialog.getAllByRole("heading", { name: "第 1 轮" })).toHaveLength(1);
    expect(vi.mocked(api).mock.calls.map(([path]) => path)).not.toContain(casePath);
    fireEvent.click(dialog.getByRole("button", { name: /^关闭$/ }));
    expect(revokeBlobUrl).toHaveBeenCalledWith("blob:floor-plan");
    expect(revokeBlobUrl).toHaveBeenCalledWith("blob:video");
  });

  it("keeps the Case dialog open and allows retry when loading its summary fails", async () => {
    const original = vi.mocked(api).getMockImplementation()!;
    let attempts = 0;
    vi.mocked(api).mockImplementation(async (path, options) => {
      if (path === "/api/datasets/ds_test/cases/case_test?view=summary") {
        if (++attempts === 1) throw new Error("暂时无法加载");
        return { ...datasetCase, has_session_snapshot: false, dataset_revision: 2 };
      }
      return original(path, options);
    });
    render(<DatasetsView active />);
    fireEvent.click(await screen.findByRole("button", { name: "查看 Case session_test" }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(await dialog.findByRole("alert")).toHaveTextContent("暂时无法加载");
    fireEvent.click(dialog.getByRole("button", { name: "重试" }));
    expect(await dialog.findByDisplayValue("整理客户报告")).toBeVisible();
  });

  it("switches collections next to their detail without losing the directory", async () => {
    const other = { ...dataset, name: "另一个数据集", dataset_id: "ds_other", case_count: 0 };
    const original = vi.mocked(api).getMockImplementation()!;
    vi.mocked(api).mockImplementation(async (path, options) => {
      if (path.startsWith("/api/datasets?") && path.includes("purpose=historical_regression")) return { datasets: [dataset, other], total: 2 };
      if (path.startsWith("/api/datasets/ds_other?")) return { ...other, cases: [], total: 0 };
      if (path.startsWith("/api/datasets/ds_other/runs?")) return { runs: [], total: 0 };
      return original(path, options);
    });
    render(<DatasetsView active />);
    expect(await screen.findByRole("heading", { name: "测试数据集" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "另一个数据集" }));
    expect(await screen.findByRole("heading", { name: "另一个数据集" })).toBeVisible();
    expect(screen.getByRole("button", { name: "测试数据集" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "整理客户报告" })).not.toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).get("dataset")).toBe("ds_other");
  });
  it("updates the open detail when a dataset is renamed from its directory", async () => {
    let item = dataset;
    const original = vi.mocked(api).getMockImplementation()!;
    vi.mocked(api).mockImplementation(async (path, options) => {
      if (path === "/api/datasets/ds_test" && options?.method === "PATCH") {
        item = { ...item, ...JSON.parse(String(options.body)) };
        return item;
      }
      if (path.startsWith("/api/datasets?") && path.includes("purpose=historical_regression")) return { datasets: [item], total: 1 };
      if (path.startsWith("/api/datasets/ds_test?")) return { ...item, cases: [datasetCase], total: 1 };
      return original(path, options);
    });
    render(<DatasetsView active />);
    await screen.findByRole("heading", { name: "测试数据集" });
    fireEvent.click(screen.getByRole("button", { name: "编辑 测试数据集" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByDisplayValue("测试数据集"), { target: { value: "新名称" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "保存" }));
    expect(await screen.findByRole("heading", { name: "新名称" })).toBeVisible();
    expect(screen.getByRole("button", { name: /^新名称$/ })).toBeVisible();
  });

  it("submits a background batch and prevents repeat starts while it runs", async () => {
    const original = vi.mocked(api).getMockImplementation()!;
    vi.mocked(api).mockImplementation(async (path: string, opts?: RequestInit) => {
      if (path === "/api/datasets/ds_test/runs" && opts?.method === "POST") return { ...batch, status: "running", completed: 0 };
      if (path.startsWith("/api/datasets/ds_test/runs")) {
        if (path.includes("batch_test")) return { ...batch, status: "running", completed: 0 };
        return { runs: [], total: 0 };
      }
      return original(path, opts);
    });
    render(<DatasetsView active />);
    fireEvent.click(await screen.findByRole("button", { name: "测试数据集" }));
    fireEvent.click(await screen.findByRole("button", { name: "批量重回放" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "开始重回放" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(api).toHaveBeenCalledWith("/api/datasets/ds_test/runs", expect.objectContaining({ method: "POST", body: "{}" }));
    expect(screen.getByRole("button", { name: "批量重回放" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "停止" })).toBeEnabled();
  });

  it("saves exactly the selected Session IDs from the overview", async () => {
    vi.mocked(api).mockResolvedValue(dataset);
    const saved = vi.fn();
    render(<DatasetSelectionDialog selection={{ session_ids: ["session-a", "session-b"] }} selectionCount={2} onClose={() => {}} onSaved={saved} />);
    fireEvent.change(screen.getByLabelText("数据集名称"), { target: { value: "导出回归集" } });
    fireEvent.click(screen.getByRole("button", { name: "创建数据集" }));
    await waitFor(() => expect(saved).toHaveBeenCalledWith(dataset));
    expect(api).toHaveBeenCalledWith("/api/datasets", expect.objectContaining({ body: JSON.stringify({ name: "导出回归集", description: "", session_ids: ["session-a", "session-b"] }) }));
    expect(api).not.toHaveBeenCalledWith(expect.stringContaining("/conversations"), expect.anything());
  });
});
