// @vitest-environment jsdom
import { api } from "@/api/client";
import DashboardView from "@/features/skills/DashboardView";
import { toastErr,toastOk } from "@/lib/toast";
import "@testing-library/jest-dom/vitest";
import { cleanup,fireEvent,render,screen,waitFor } from "@testing-library/react";
import { afterEach,beforeEach,expect,it,vi } from "vitest";

vi.mock("@/api/client", async importOriginal => ({
  ...await importOriginal<typeof import("@/api/client")>(), api: vi.fn(),
}));
vi.mock("@/features/sessions/hooks/useSessionList", () => ({
  useSessionList: () => ({
    rows: [], total: 0, page: 1, setPage: vi.fn(), reload: vi.fn(), stats: null, skillCounts: [],
  }),
}));
vi.mock("@/features/skills/dashboard/SetupChecklist", () => ({ default: () => null }));
vi.mock("@/lib/toast", () => ({ toastErr: vi.fn(), toastOk: vi.fn() }));
const command = vi.hoisted(() => vi.fn());
vi.mock("@/features/skills/api/skillJobs", () => ({ runSkillCommand: command }));
const mockApi = vi.mocked(api);
let failSkills = false;
beforeEach(() => {
  vi.clearAllMocks();
  command.mockReset();
  failSkills = false;
  window.history.replaceState(null, "", "/");
  mockApi.mockReset();
  mockApi.mockImplementation(async path => {
    if (path === "/api/skills") {
      if (failSkills) throw new Error("MA HTTP 503: CloudUnavailable");
      return { skills: [{ name: "video-core", skill_id: "remote-core", version: 53, connection_id: "video" }] };
    }
    if (path.startsWith("/api/skill-candidates")) return { candidates: [], total: 0 };
    if (path === "/api/ma/connections") return { connections: [] };
    return {};
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("opens the exact session from a reference URL", async () => {
  const archiveId = "session_ma_ea54cfa389b689ede589bd54478feda8";
  const sourceId = "sesn-20261126031232-wawcjh7oro";
  window.history.replaceState(null, "", `/?view=dashboard&tenant=demo&session_ref=${archiveId}`);
  const original = mockApi.getMockImplementation()!;
  mockApi.mockImplementation(async (path, options) => {
    if (path === `/api/sessions/${archiveId}/content`) return {
      summary: { title: "被引用的会话" },
      _summary: `<session>${archiveId}</session> 使用了 <skill>demo</skill>。`,
      runtime: { connection_id: "video" },
      meta: { ma_parent_session_id: sourceId },
    };
    if (path === "/api/skills/demo") return { name: "demo" };
    return original(path, options);
  });
  render(<DashboardView active onNavigate={vi.fn()} />);
  expect(await screen.findByRole("heading", { name: "被引用的会话" })).toBeVisible();
  expect(screen.getByRole("link", { name: `在 MA 打开会话：${sourceId}` })).toHaveAttribute(
    "href", `https://console.volcengine.com/ark/region:cn-beijing/managed-agents/sessions/${sourceId}/view`,
  );
  fireEvent.click(screen.getByRole("button", { name: "Skill：demo" }));
  expect(await screen.findByRole("dialog", { name: "demo" })).toBeVisible();
  expect(mockApi).toHaveBeenCalledWith("/api/skills/demo", expect.objectContaining({
    headers: { "X-MA-Connection-Id": "video" },
  }));
});

it.each([
  ["experience_review", "not_run", 0, "历史结果 · 未回放"],
  ["candidate_execution", "not_run", 0, "候选执行验证 · 未对比"],
  ["full_ab", "not_run", 0, "未形成 A/B 结论"],
  ["full_ab", "accept", 2, "指标改善"],
])("only reports metric improvement for completed A/B: %s / %s", async (method, abVerdict, completed, label) => {
  const original = mockApi.getMockImplementation()!;
  mockApi.mockImplementation(async (path, options) => path.startsWith("/api/skill-candidates?") ? {
    candidates: [{ job_id: "verdict-fixture", skill_name: "visual-review", evaluation: {
      recommended_publish: true,
      replay: { validation_method: method, verdict: "accept", ab_verdict: abVerdict, ab_completed: completed },
    } }], total: 1,
  } : original(path, options));
  render(<DashboardView active onNavigate={vi.fn()} />);
  expect(await screen.findByText(label)).toBeVisible();
  if (label !== "指标改善") expect(screen.queryByText("指标改善")).not.toBeInTheDocument();
});

it("shows candidates while the cloud Skill list is still pending", async () => {
  let finishSkills!: () => void;
  const original = mockApi.getMockImplementation()!;
  mockApi.mockImplementation(async (path, options) => {
    if (path === "/api/skills") return new Promise(resolve => {
      finishSkills = () => resolve({ skills: [] });
    });
    if (path.startsWith("/api/skill-candidates?")) return {
      candidates: [{ job_id: "slow-cloud", skill_name: "visual-review", evaluation: {
        recommended_publish: true,
        replay: { validation_method: "full_ab", ab_verdict: "accept", ab_completed: 2 },
      } }], total: 1,
    };
    return original(path, options);
  });
  render(<DashboardView active onNavigate={vi.fn()} />);
  try {
    expect(await screen.findByText("指标改善")).toBeVisible();
  } finally {
    finishSkills?.();
  }
});

it.each([
  ["candidate_execution", "候选执行失败"],
  ["full_ab", "回放失败"],
])("labels evaluation failures by validation method: %s", async (method, label) => {
  const original = mockApi.getMockImplementation()!;
  mockApi.mockImplementation(async (path, options) => path.startsWith("/api/skill-candidates?") ? {
    candidates: [{ job_id: "failed-fixture", skill_name: "failed", evaluation: {
      replay: { validation_method: method, error: "MA Replay branch deadline exceeded" },
    } }], total: 1,
  } : original(path, options));
  render(<DashboardView active onNavigate={vi.fn()} />);
  expect(await screen.findByText(label)).toBeVisible();
});

it("distinguishes cloud publication from actual Agent bindings", async () => {
  const original = mockApi.getMockImplementation()!;
  mockApi.mockImplementation(async (path, options) => path === "/api/skills" ? { skills: [
    { name: "unmounted", version: 2, connection_id: "video", bound_versions: {} },
    { name: "mounted", version: 2, connection_id: "video", bound_versions: { root: "2" } },
    { name: "id-only", version: 2, connection_id: "video", agents: ["root"], bound_versions: {} },
    { name: "mixed", version: 2, connection_id: "video", agents: ["root", "member"], bound_versions: { root: "2" } },
    { name: "outdated", version: 2, connection_id: "video", bound_versions: { root: "1" } },
  ] } : original(path, options));
  render(<DashboardView active onNavigate={vi.fn()} />);
  expect(await screen.findByText("已发布，未挂载")).toBeVisible();
  expect(screen.getByText("已挂载")).toBeVisible();
  expect(screen.getByText("已挂载，版本未确认")).toBeVisible();
  expect(screen.getByText("已挂载，部分版本未确认")).toBeVisible();
  expect(screen.getByText("已挂载旧版本")).toBeVisible();
});

function publishCandidateFixture() {
  let published = false;
  const evaluation = {
    status: "evaluated", recommended_publish: true,
    replay: { validation_method: "full_ab", verdict: "accept", ab_verdict: "accept", ab_completed: 1,
      runtime_gate: { status: "passed" },
      checklist: { baseline: { all_satisfied: true, total: 1 }, candidate: { all_satisfied: true, total: 1 } } },
  };
  const candidate = { job_id: "force-fixture", skill_name: "video-core", candidate_revision: 3,
    current_skill_md: "BASELINE", candidate_skill_md: "CANDIDATE", evaluation };
  const original = mockApi.getMockImplementation()!;
  mockApi.mockImplementation(async (path, options) => {
    if (path === "/api/skills") return { skills: [{ name: "video-core", version: published ? 54 : 53 }] };
    if (path.startsWith("/api/skill-candidates/force-fixture/")) return candidate;
    if (path.startsWith("/api/skill-candidates?")) return {
      candidates: published ? [] : [candidate], total: published ? 0 : 1,
    };
    return original(path, options);
  });
  command.mockResolvedValue(evaluation);
  return { markPublished: () => { published = true; } };
}

it("sends explicit full AB evaluation from the dashboard without publishing", async () => {
  publishCandidateFixture();
  render(<DashboardView active canManage onNavigate={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "查看回放并发布" }));
  fireEvent.click(await screen.findByRole("button", { name: "重新执行 A/B 评估" }));
  await waitFor(() => expect(command).toHaveBeenCalledWith(
    "/api/skill-candidates/force-fixture/evaluate?refresh=true",
    expect.objectContaining({ body: JSON.stringify({ validation_method: "full_ab" }) }),
  ));
  expect(command.mock.calls.some(([path]) => path.endsWith("/validate"))).toBe(false);
});

it("refreshes the Skill version after validated publication finishes", async () => {
  const fixture = publishCandidateFixture();
  let finish!: (value: unknown) => void;
  command.mockImplementation(path => path.endsWith("/validate")
    ? new Promise(done => { finish = done; }) : Promise.resolve({}));
  vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<DashboardView active canManage onNavigate={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "查看回放并发布" }));
  fireEvent.click(await screen.findByRole("button", { name: "按验证结论发布" }));
  expect(await screen.findByRole("button", { name: "发布中…" })).toBeDisabled();
  expect(command).toHaveBeenCalledWith("/api/skill-candidates/force-fixture/validate", expect.objectContaining({
    body: JSON.stringify({ mode: "auto", candidate_revision: 3 }),
  }));
  fixture.markPublished();
  finish({ status: "published", accepted: true, version: 54 });
  expect(await screen.findByText("v54")).toBeVisible();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(screen.queryByRole("button", { name: "查看回放并发布" })).not.toBeInTheDocument();
  expect(toastOk).toHaveBeenCalledWith("发布结果", "published (v54)");
});

it("keeps an unpublished candidate open and reports the blocking result", async () => {
  publishCandidateFixture();
  command.mockResolvedValue({ status: "inconclusive", evaluation: { replay: { reason: "执行验证门禁未通过" } } });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<DashboardView active canManage onNavigate={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "查看回放并发布" }));
  fireEvent.click(await screen.findByRole("button", { name: "按验证结论发布" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("执行验证门禁未通过");
  expect(screen.getByRole("dialog")).toBeVisible();
  expect(screen.getByText("v53")).toBeVisible();
  expect(toastErr).toHaveBeenCalledWith("发布失败", "执行验证门禁未通过");
  expect(toastOk).not.toHaveBeenCalledWith("发布结果", expect.anything());
});

it("shows failed Skill loading and recovers on retry instead of calling it an empty registry", async () => {
  failSkills = true;
  render(<DashboardView active onNavigate={vi.fn()} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Skills 加载失败");
  expect(screen.queryByText("注册表为空")).not.toBeInTheDocument();
  failSkills = false;
  fireEvent.click(screen.getByRole("button", { name: "重试加载 Skills" }));
  expect(await screen.findByText("video-core")).toBeVisible();
  expect(screen.getByText("v53")).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("keeps last successful cloud Skills visible if a refresh fails", async () => {
  render(<DashboardView active onNavigate={vi.fn()} />);
  await screen.findByText("video-core");
  failSkills = true;
  fireEvent.click(screen.getByRole("button", { name: "刷新" }));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("上次成功加载的数据"));
  expect(screen.getByText("video-core")).toBeVisible();
  expect(screen.getByText("v53")).toBeVisible();
});
