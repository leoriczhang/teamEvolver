// @vitest-environment jsdom
import { api } from "@/api/client";
import DashboardView from "@/features/skills/DashboardView";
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
const mockApi = vi.mocked(api);
let failSkills = false;
beforeEach(() => {
  vi.clearAllMocks();
  failSkills = false;
  window.history.replaceState(null, "", "/");
  mockApi.mockReset();
  mockApi.mockImplementation(async path => {
    if (path === "/api/skills") {
      if (failSkills) throw new Error("MA HTTP 503: CloudUnavailable");
      return { skills: [{ name: "video-core", skill_id: "remote-core", version: 53, connection_id: "video" }] };
    }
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
  render(<DashboardView active mode="sessions" onNavigate={vi.fn()} />);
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

it("distinguishes cloud publication from actual Agent bindings", async () => {
  const original = mockApi.getMockImplementation()!;
  mockApi.mockImplementation(async (path, options) => path === "/api/skills" ? { skills: [
    { name: "unmounted", version: 2, connection_id: "video", bound_versions: {} },
    { name: "mounted", version: 2, connection_id: "video", bound_versions: { root: "2" } },
    { name: "id-only", version: 2, connection_id: "video", agents: ["root"], bound_versions: {} },
    { name: "mixed", version: 2, connection_id: "video", agents: ["root", "member"], bound_versions: { root: "2" } },
    { name: "outdated", version: 2, connection_id: "video", bound_versions: { root: "1" } },
  ] } : original(path, options));
  render(<DashboardView active mode="skills" onNavigate={vi.fn()} />);
  expect(await screen.findByText("已发布，未挂载")).toBeVisible();
  expect(screen.getByText("已挂载")).toBeVisible();
  expect(screen.getByText("已挂载，版本未确认")).toBeVisible();
  expect(screen.getByText("已挂载，部分版本未确认")).toBeVisible();
  expect(screen.getByText("已挂载旧版本")).toBeVisible();
});

it("shows failed Skill loading and recovers on retry instead of calling it an empty registry", async () => {
  failSkills = true;
  render(<DashboardView active mode="skills" onNavigate={vi.fn()} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Skills 加载失败");
  expect(screen.queryByText("注册表为空")).not.toBeInTheDocument();
  failSkills = false;
  fireEvent.click(screen.getByRole("button", { name: "重试加载 Skills" }));
  expect(await screen.findByText("video-core")).toBeVisible();
  expect(screen.getByText("v53")).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("keeps last successful cloud Skills visible if a refresh fails", async () => {
  render(<DashboardView active mode="skills" onNavigate={vi.fn()} />);
  await screen.findByText("video-core");
  failSkills = true;
  fireEvent.click(screen.getByRole("button", { name: "刷新" }));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("上次成功加载的数据"));
  expect(screen.getByText("video-core")).toBeVisible();
  expect(screen.getByText("v53")).toBeVisible();
});
