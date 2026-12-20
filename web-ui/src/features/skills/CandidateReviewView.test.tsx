// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import CandidateReviewView from "./CandidateReviewView";

const mocks = vi.hoisted(() => ({ api: vi.fn() }));
vi.mock("@/api/client", () => ({
  api: (path:string,...args:unknown[]) => path.startsWith("/api/skill-consolidation/jobs?")
    ? Promise.resolve({jobs:[],has_more:false}) : mocks.api(path,...args),
  tenantHeaders: () => new Headers(), getActiveTenantId: () => "review-test",
}));
vi.mock("@/features/ma/CandidateTargets", () => ({ default: () => null }));
vi.stubGlobal("ResizeObserver", class {
  observe() {}
  unobserve() {}
  disconnect() {}
});
vi.mock("@/features/skills/dashboard/CandidateFeedback", () => ({
  default: ({ readOnly }: { readOnly: boolean }) => <span data-testid="feedback-mode">{String(readOnly)}</span>,
}));
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("candidate replay state", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("submits the reviewed revision and reason from the rejection dialog", async () => {
    const candidate = { job_id: "candidate", candidate_revision: 3, skill_name: "demo", review_status: "open" };
    mocks.api.mockImplementation(async (path: string) =>
      path.endsWith("/reject") ? {} : { candidates: [candidate] });
    render(<CandidateReviewView active canManage />);
    fireEvent.click(await screen.findByRole("button", { name: "驳回" }));
    const dialog = await screen.findByRole("dialog", { name: "驳回候选" });
    fireEvent.change(within(dialog).getByLabelText("原因分类（选填）"), { target: { value: "team_policy" } });
    fireEvent.change(within(dialog).getByLabelText("驳回说明（选填）"), { target: { value: "客户特例不能沉淀为通用步骤" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "确认驳回" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/api/skill-candidates/candidate/reject", expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ category: "team_policy", reason: "客户特例不能沉淀为通用步骤", candidate_revision: 3 }),
    })));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("does not turn empty published candidate records into failed checks or replay verdicts", async () => {
    const candidate = {
      job_id: "published-candidate", candidate_revision: 2, skill_name: "published-demo",
      review_status: "published", published_version: 8, static_validation: {}, evaluation: {},
    };
    mocks.api.mockImplementation(async (path: string) =>
      path.includes("/detail") ? candidate : { candidates: [candidate] });
    render(<CandidateReviewView active initialScope="published" />);
    await screen.findByText("v8");
    expect(screen.getByText("未记录候选验证")).toBeTruthy();
    expect(screen.getByText("未记录静态检查")).toBeTruthy();
    expect(screen.queryByText("静态检查失败")).toBeNull();
    expect(screen.queryByText("无法确定")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "查看详情" }));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("暂无可展示的验证结果。")).toBeTruthy();
    expect(within(dialog).getByText("未记录静态检查")).toBeTruthy();
    expect(within(dialog).queryByText(/Checklist.*无法确定/)).toBeNull();
  });

  it("keeps review details open when publication does not write a version", async () => {
    const candidate = {
      job_id: "candidate", candidate_revision: 4, skill_name: "demo", review_status: "open",
      candidate_skill_md: "CANDIDATE", current_skill_md: "CURRENT",
      evaluation: { recommended_publish: true, replay: { verdict: "accept", validation_method: "full_ab",
        ab_verdict: "accept", ab_completed: 1, runtime_gate: { status: "passed" },
        checklist: { baseline: { all_satisfied: true, total: 1 }, candidate: { all_satisfied: true, total: 1 } } } },
    };
    mocks.api.mockImplementation(async (path: string) => {
      if (path.endsWith("/detail?include_replay=false")) return candidate;
      if (path === "/api/skill-candidates/candidate/validate") {
        return { job_id: "publish-check", status_url: "/api/jobs/publish-check" };
      }
      if (path === "/api/jobs/publish-check") return { status: "succeeded" };
      if (path === "/api/skill-evolution/jobs/publish-check/result") return {
        result: { status: "inconclusive", evaluation: { replay: { reason: "执行门禁不满足" } } },
      };
      return { candidates: [candidate] };
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<CandidateReviewView active canManage />);
    fireEvent.click(await screen.findByRole("button", { name: "查看回放并发布" }));
    fireEvent.click(await screen.findByRole("button", { name: "按验证结论发布" }));
    expect((await screen.findByRole("alert")).textContent).toContain("执行门禁不满足");
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(mocks.api).toHaveBeenCalledWith("/api/skill-candidates/candidate/validate", expect.objectContaining({
      body: JSON.stringify({ mode: "auto", candidate_revision: 4 }),
    }));
  });

  it("shows active server progress even when an older evaluation is cached", async () => {
    mocks.api.mockResolvedValue({
      candidates: [{
        job_id: "candidate", skill_name: "demo", review_status: "validating",
        replay_progress: { total: 6, completed: 2, succeeded: 2, failed: 0 },
        evaluation: { recommended_publish: false, replay: { verdict: "inconclusive" } },
      }],
    });
    const view = render(<CandidateReviewView active />);
    expect(await screen.findByText("评估中 2/6")).toBeTruthy();
    expect(mocks.api).toHaveBeenCalledWith("/api/skill-candidates?compact=true&scope=open");
    expect(screen.queryByText("已完成")).toBeNull();
    expect(screen.queryByText("持平 / 有增加")).toBeNull();
    view.unmount();
  });

  it("distinguishes an inconclusive evaluation from efficiency regression", async () => {
    mocks.api.mockResolvedValue({
      candidates: [{
        job_id: "candidate", skill_name: "demo", review_status: "open",
        evaluation: { recommended_publish: false, replay: { verdict: "inconclusive" } },
      }],
    });
    const view = render(<CandidateReviewView active />);
    await waitFor(() => expect(screen.getByText("无法确定")).toBeTruthy());
    expect(screen.queryByText("持平 / 有增加")).toBeNull();
    view.unmount();
  });

  it("labels a queued publication confirmation as publishing instead of evaluating", async () => {
    mocks.api.mockResolvedValue({ candidates: [{
      job_id: "candidate", skill_name: "demo", review_status: "validating", publication_pending: true,
      evaluation: { recommended_publish: false, replay: { verdict: "inconclusive" } },
    }] });
    render(<CandidateReviewView active />);
    expect(await screen.findByText("发布中…")).toBeTruthy();
    expect(screen.queryByText(/评估中/)).toBeNull();
  });

  it("keeps open candidates actionable when the API returns an empty decision object", async () => {
    mocks.api.mockResolvedValue({
      candidates: [{
        job_id: "candidate", skill_name: "demo", review_status: "open", decision: {},
        evaluation: { recommended_publish: false, replay: { verdict: "inconclusive" } },
      }],
    });
    const view = render(<CandidateReviewView active canManage />);
    await screen.findByText("demo");
    expect(screen.getByTestId("feedback-mode").textContent).toBe("false");
    expect(screen.getByRole("button", { name: "重新评估" })).toBeTruthy();
    view.unmount();
  });

  it("shows failed publication separately from the saved evaluation", async () => {
    mocks.api.mockResolvedValue({ candidates: [{
      job_id: "candidate", skill_name: "demo", review_status: "open", publication_pending: false,
      operation_error: { job_id: "failed", status: "failed", code: "retries_exhausted", phase: "publish" },
      evaluation: { recommended_publish: false, replay: { verdict: "inconclusive" } },
    }] });
    render(<CandidateReviewView active canManage />);
    expect(await screen.findByText("发布失败")).toBeTruthy();
    expect(screen.getByText("无法确定")).toBeTruthy();
    expect(screen.queryByText("发布中…")).toBeNull();
    expect((screen.getByRole("button", { name: "查看回放并发布" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("shows blocked acceptance without inventing an efficiency conclusion", async () => {
    mocks.api.mockResolvedValue({
      candidates: [{
        job_id: "candidate", skill_name: "demo", review_status: "open",
        evaluation: { status: "blocked", recommended_publish: false,
          replay: { status: "blocked", reason: "历史输入附件缺失" } },
      }],
    });
    const view = render(<CandidateReviewView active canManage />);
    expect(await screen.findByText("评估受阻")).toBeTruthy();
    expect(screen.getByText("历史输入附件缺失")).toBeTruthy();
    expect(screen.getByText("无法确定")).toBeTruthy();
    expect(screen.queryByText("评估结束")).toBeNull();
    expect(screen.queryByText("持平 / 有增加")).toBeNull();
    expect(mocks.api.mock.calls.every(([path]) => path === "/api/skill-candidates?compact=true&scope=open")).toBe(true);
    view.unmount();
  });

  it("loads actual detail on click without claiming that compact content is absent", async () => {
    let resolveDetail!: (detail: any) => void;
    const pending = new Promise(resolve => { resolveDetail = resolve; });
    mocks.api.mockImplementation((path: string) => path.includes("/detail")
      ? pending : Promise.resolve({ candidates: [{
        job_id: "candidate", candidate_revision: 4, skill_name: "demo",
        evaluation: { summary_only: true, replay: { verdict: "inconclusive" } },
      }] }));
    render(<CandidateReviewView active />);
    fireEvent.click(await screen.findByRole("button", { name: "查看详情" }));
    expect(screen.getByText("正在加载候选详情…")).toBeTruthy();
    expect(screen.queryByText("（无候选内容）")).toBeNull();
    expect(mocks.api).toHaveBeenCalledWith("/api/skill-candidates/candidate/detail?include_replay=false");
    resolveDetail({ job_id: "candidate", candidate_revision: 4, skill_name: "demo",
      current_skill_md: "CURRENT REAL SKILL", candidate_skill_md: "CANDIDATE REAL SKILL",
      evaluation: { replay_details_omitted: true, replay: { verdict: "inconclusive" } } });
    expect((await screen.findAllByText("CURRENT REAL SKILL")).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "加载完整回放证据" })).toBeTruthy();
    expect(screen.queryByText("正在加载候选详情…")).toBeNull();
  });

  it("exposes detail request errors and allows a retry", async () => {
    mocks.api.mockImplementation((path: string) => path.includes("/detail")
      ? Promise.reject(new Error("网络中断")) : Promise.resolve({ candidates: [{
        job_id: "candidate", skill_name: "demo",
        evaluation: { summary_only: true, replay: { verdict: "inconclusive" } },
      }] }));
    render(<CandidateReviewView active />);
    fireEvent.click(await screen.findByRole("button", { name: "查看详情" }));
    expect((await screen.findByRole("alert")).textContent).toContain("网络中断");
    expect(screen.getByRole("button", { name: "重试" })).toBeTruthy();
    expect(screen.queryByText("（无候选内容）")).toBeNull();
  });

  it("opens source and changes before any validation and keeps the same page after verified publication", async () => {
    let published = false;
    const candidate = {
      job_id: "editing-case", skill_name: "film-production", candidate_revision: 4, base_version: 7,
      rationale: "保留旁白接缝的上下文。", source_datasets: [{ dataset_id: "source-4", name: "候选来源 r4" }],
      current_skill_md: "baseline", candidate_skill_md: "with new delivery rules",
    };
    mocks.api.mockImplementation(async (path: string) => {
      if (path.includes("/detail")) return { ...candidate, review_status: published ? "published" : "open",
        ...(published ? { published_version: 8, decided_at: "2026-12-08T00:00:00Z", publication: {
          origin: "te_original", trigger: "manual", approval: "confirmed", verification: "partial",
          passed: 1, failed: 1, total: 2, reason: "裁判漏看了成片字幕",
          runs: [{ run_id: "passed-run", outcome: "passed" }, { run_id: "failed-run", outcome: "failed" }],
        } } : {}),
      };
      if (path === "/api/skill-candidates/editing-case/validate") {
        expect(published).toBe(false);
        return { job_id: "publish-case", status_url: "/api/jobs/publish-case" };
      }
      if (path === "/api/jobs/publish-case") return { status: "succeeded" };
      if (path === "/api/skill-evolution/jobs/publish-case/result") {
        published = true;
        return { result: { status: "published", version: 8 } };
      }
      return { runs: [], has_more: false };
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const navigate = vi.fn();
    render(<CandidateReviewView active canManage initialCandidateId="editing-case" onSelectCandidate={navigate} />);
    expect(await screen.findByRole("heading", { name: "film-production" })).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "来源" })).getByRole("link", { name: "候选来源 r4" })
      .getAttribute("href")).toContain("dataset=source-4");
    expect(within(screen.getByRole("region", { name: "改动" })).getByText("with new delivery rules")).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "验证" })).getByRole("button", { name: "开始验证" })).toBeTruthy();
    expect(mocks.api.mock.calls.some(([path]) => path.endsWith("/evaluate"))).toBe(false);
    const publication = within(screen.getByRole("region", { name: "发布" }));
    fireEvent.change(publication.getByLabelText("人工确认理由（选填）"), { target: { value: "裁判漏看了成片字幕" } });
    fireEvent.click(publication.getByRole("button", { name: "人工确认发布" }));
    expect(await screen.findByText("已发布 · v8")).toBeTruthy();
    expect(screen.getByText("回放 1/2 通过")).toBeTruthy();
    expect(screen.getByText("TE 原样发布")).toBeTruthy();
    expect(screen.getByText("人工手动发布")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "film-production" })).toBeTruthy();
    expect(navigate).not.toHaveBeenCalled();
    expect(mocks.api).toHaveBeenCalledWith("/api/skill-candidates/editing-case/validate", expect.objectContaining({
      body: JSON.stringify({ mode: "confirm", candidate_revision: 4, confirmation_reason: "裁判漏看了成片字幕" }),
    }));
  });

  it("uses explicit full A/B validation without submitting a release", async () => {
    const candidate = {
      job_id: "explicit-ab", skill_name: "demo", review_status: "open", candidate_revision: 3,
      evaluation: { status: "evaluated", replay: { verdict: "inconclusive" } },
    };
    mocks.api.mockImplementation(async (path: string) => {
      if (path.includes("/detail")) return candidate;
      if (path.includes("/evaluate")) return { job_id: "ab-job", status_url: "/api/jobs/ab-job" };
      if (path === "/api/jobs/ab-job") return { status: "succeeded" };
      if (path.includes("/result")) return { result: { status: "evaluated", evaluation: candidate.evaluation } };
      return { runs: [], has_more: false };
    });
    render(<CandidateReviewView active canManage initialCandidateId="explicit-ab" onSelectCandidate={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "重新执行 A/B 评估" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith(
      "/api/skill-candidates/explicit-ab/evaluate?refresh=true",
      expect.objectContaining({ body: JSON.stringify({ validation_method: "full_ab" }) }),
    ));
    expect(mocks.api.mock.calls.some(([path]) => path.endsWith("/validate"))).toBe(false);
  });
});
