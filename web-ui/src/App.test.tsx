// @vitest-environment jsdom
import App from "@/App";
import { api } from "@/api/client";
import "@testing-library/jest-dom/vitest";
import { act,cleanup,fireEvent,render,screen,waitFor,within } from "@testing-library/react";
import { afterEach,beforeEach,describe,expect,it,vi } from "vitest";

const state = vi.hoisted(() => ({
  customerMode: true,
  openVikingConfigured: true,
  tenantId: "default",
  role: "admin" as "admin" | "user",
  platform: true,
  membership: true,
  calendarCandidate: null as Record<string, unknown> | null,
  openCandidates: [] as Array<Record<string, unknown>>,
  activeJobs: [] as Array<Record<string, unknown>>,
  calendarJobs: [] as Array<Record<string, unknown>>,
}));
vi.mock("@/api/client", () => ({
  api: vi.fn(async (path: string) => {
    if (path === "/api/client-credentials") return { items: [] };
    if (path === "/api/agent-connections?mine=true") return { agents: [] };
    if (path === "/api/sharing-config") {
      return {
        endpoint: "http://openviking.test",
        api_key_present: state.openVikingConfigured,
      };
    }
    if (path.startsWith("/api/skill-candidates?scope=all")) {
      return { candidates: state.calendarCandidate ? [state.calendarCandidate] : [], has_more: false };
    }
    if (path.startsWith("/api/skill-candidates?scope=open")) return { candidates: state.openCandidates, has_more: false };
    if (path.startsWith("/api/skill-candidates?scope=published")) return { candidates: [], has_more: false };
    if (path.startsWith("/api/jobs/active?")) return { jobs: state.activeJobs, has_more: false };
    if (path.startsWith("/api/jobs/history?")) return { jobs: state.calendarJobs, has_more: false };
    if (path === "/api/jobs/finished-experience/activity") return state.calendarJobs[0];
    if (path === "/api/jobs/finished-experience/activity/checkpoints") return {
      events: [{ id: "result:final", at: new Date().toISOString(), step: "最终结果", candidate: "generated-candidate" }],
      truncated: false,
    };
    if (path === "/api/jobs/running-id/activity") return { ...state.activeJobs[0], subject: "film-production", completed: 2, total: 4 };
    if (path === "/api/replays/skill?limit=100") return { runs: [], has_more: false };
    if (path === "/history?limit=100") return { cycles: [] };
    if (path.startsWith("/api/operations/task-logs?")) return {
      items: [{
        id: "1", occurred_at: "2026-12-09T10:00:00Z", task_id: "evolve:known", task_kind: "skill.evolve",
        attempt: 1, level: "error", event: "model.output_invalid",
        details: { reason: "output_truncated", model: "sample-model" },
      }], next_cursor: null,
    };
    if (path.startsWith("/api/skill-evolution/daily-report?")) {
      const params = new URL(path, "https://te.test").searchParams;
      const day = params.get("day");
      return {
        day, tenant_id: state.tenantId,
        report: day === "2025-08-04" ? null : {
          start: "2026-12-04T23:00:00+08:00", end: "2026-12-05T23:00:00+08:00",
          replay_start: "2026-12-03T23:00:00+08:00",
          events: [{ candidate_id: "saved", seq: 1, revision: 1, skill_name: "video-compose", kind: "candidate",
            created_at: "2026-12-05T12:00:00Z" }],
          replays: [],
          brief: { changes: [], experiences: [], unavailable: [], historical_incomplete: false },
        },
      };
    }
    return {
      authenticated: true,
      needs_setup: false,
      customer_mode: state.customerMode,
      active_tenant_id: state.membership ? state.tenantId : null,
      available_tenants: state.membership ? [{ tenant_id: state.tenantId, display_name: state.tenantId, status: "active" }] : [],
      user: { id: state.role, display_name: state.role === "admin" ? "Admin" : "User", role: state.role,
        platform_role: state.platform ? "platform_admin" : "user", tenant_role: state.role === "admin" ? "tenant_admin" : "member" },
    };
  }),
  getActiveTenantId: () => state.tenantId,
  setActiveTenantId: vi.fn(), setTenantHeaderAllowed: vi.fn(),
  listTenants: vi.fn(async () => ({ mode: "postgres", tenants: [
    { tenant_id: "default", display_name: "Default", status: "active" },
    { tenant_id: "account-a", display_name: "Account A", status: "active" },
  ] })),
}));
vi.mock("@/features/skills/DashboardView", () => ({ default: () => <div>dashboard-body</div> }));
vi.mock("@/features/admin/UsersView", () => ({ default: () => <div>users-body</div> }));
vi.mock("@/features/tenants/MembersView", () => ({ default: () => <div>members-body</div> }));
vi.mock("@/features/admin/ModelSettingsView", () => ({ default: () => <div>model-body</div> }));
vi.mock("@/features/skills/CandidateReviewView", () => ({
  default: ({ initialCandidateId }: { initialCandidateId?: string }) =>
    <div>review-body{initialCandidateId && <span>{initialCandidateId}</span>}</div>,
}));
vi.mock("@/features/operations/HealthView", () => ({
  default: ({
    onSharingConfigChange,
  }: {
    onSharingConfigChange?: (config: {
      endpoint: string;
      api_key_present: boolean;
    }) => void;
  }) => (
    <>
      <div>health-body</div>
      <button
        type="button"
        onClick={() => onSharingConfigChange?.({
          endpoint: "http://openviking.test",
          api_key_present: true,
        })}
      >
        configure-openviking
      </button>
    </>
  ),
}));
vi.mock("@/features/skills/AuditView", () => ({
  default: ({ onOpenTaskLogs }: { onOpenTaskLogs?: (id: string) => void }) => <div>
    audit-body{onOpenTaskLogs && <button onClick={() => onOpenTaskLogs("evolve:known")}>查执行日志</button>}
  </div>,
}));
vi.mock("@/features/sessions/SessionFilterView", () => ({ default: () => <div>filter-body</div> }));
vi.mock("@/features/sessions/DataSourcesView", () => ({ default: () => <div>datasource-body</div> }));
vi.mock("@/features/operations/ObservabilityView", () => ({ default: () => <div>observability-body</div> }));
vi.mock("@/features/skills/EvolutionWorkspaceView", () => ({
  default: ({ openVikingConfigured }: { openVikingConfigured: boolean }) => (
    <div>evolution-body-{String(openVikingConfigured)}</div>
  ),
}));
vi.mock("@/features/platform-docs/OpenVikingWorkspaceShell", () => ({
  default: ({ library }: { library: string }) => <div>{library}-library-body</div>,
}));
vi.mock("@/features/platform-docs/PlatformAssetsView", () => ({
  default: () => <div>platform-assets-body</div>,
}));
vi.mock("@/features/skills/SkillWorkbenchView", () => ({
  default: () => <div>skill-workbench-body</div>,
}));
vi.mock("@/features/tenants/TenantsView", () => ({ default: () => <div>tenants-body</div> }));

vi.mock("@knowledge-miner/KnowledgeBaseMiningView", () => ({ default: ({ active }: { active: boolean }) => active ? <div>knowledge-miner-body</div> : null }));
vi.mock("@skill-miner/MiningView", () => ({
  default: ({ active, page, onNavigate }: { active: boolean; page: string; onNavigate: (destination: string) => void }) => active ? (
    <div>
      <div>skill-miner-{page}</div>
      <button onClick={() => onNavigate("candidates")}>open-mined-candidates</button>
      <button onClick={() => onNavigate("sources")}>open-mining-sources</button>
    </div>
  ) : null,
}));

beforeEach(() => {
  state.customerMode = true;
  state.openVikingConfigured = true;
  state.tenantId = "default";
  state.role = "admin";
  state.platform = true;
  state.membership = true;
  state.calendarCandidate = null;
  state.openCandidates = [];
  state.activeJobs = [];
  state.calendarJobs = [];
  window.history.replaceState(null, "", "/?view=dashboard");
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("opens a settings tab from global search without losing the current tenant", async () => {
  window.history.replaceState(null, "", "/?view=dashboard&tenant=default");
  render(<App />);
  const trigger = await screen.findByRole("button", { name: "全局搜索" });
  fireEvent.keyDown(window, { key: "k", ctrlKey: true });
  const dialog = screen.getByRole("dialog", { name: "全局搜索" });
  const search = within(dialog).getByRole("combobox", { name: "搜索功能" });
  expect(search).toHaveFocus();
  fireEvent.change(search, { target: { value: "模型配置" } });
  expect(within(dialog).getByRole("option", { name: /进化模型/ })).toHaveAttribute("aria-selected", "true");
  fireEvent.keyDown(search, { key: "Enter", isComposing: true });
  expect(dialog).toBeVisible();
  fireEvent.keyDown(search, { key: "Enter" });
  expect(await screen.findByText("model-body")).toBeVisible();
  expect(screen.queryByRole("dialog", { name: "全局搜索" })).not.toBeInTheDocument();
  await waitFor(() => expect(trigger).toHaveFocus());
  const params = new URLSearchParams(window.location.search);
  expect(params.get("view")).toBe("evolution-settings");
  expect(params.get("settings_tab")).toBe("models");
  expect(params.get("tenant")).toBe("default");
});

it("hides platform-only search results from tenant admins and keeps navigation shortcuts", async () => {
  state.platform = false;
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "全局搜索" }));
  const dialog = screen.getByRole("dialog", { name: "全局搜索" });
  const search = within(dialog).getByRole("combobox", { name: "搜索功能" });
  fireEvent.change(search, { target: { value: "租户" } });
  expect(within(dialog).getByRole("option", { name: /当前租户/ })).toBeVisible();
  expect(within(dialog).queryByRole("option", { name: /平台 · 租户/ })).not.toBeInTheDocument();
  fireEvent.change(search, { target: { value: "回放" } });
  expect(within(dialog).getByRole("option", { name: /回放与发布/ })).toHaveAttribute("aria-selected", "true");
  fireEvent.keyDown(search, { key: "ArrowDown" });
  expect(within(dialog).getByRole("option", { name: /候选回放记录/ })).toHaveAttribute("aria-selected", "true");
  fireEvent.keyDown(search, { key: "Escape" });
  expect(screen.queryByRole("dialog", { name: "全局搜索" })).not.toBeInTheDocument();
});

it("only lists accessible feature entries for ordinary members", async () => {
  state.platform = false;
  state.role = "user";
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "全局搜索" }));
  const dialog = screen.getByRole("dialog", { name: "全局搜索" });
  const search = within(dialog).getByRole("combobox", { name: "搜索功能" });
  expect(within(dialog).getByRole("option", { name: /我的 Agent/ })).toBeVisible();
  expect(within(dialog).queryByRole("option", { name: /日志查询|接入中心|技能挖掘/ })).not.toBeInTheDocument();
  fireEvent.change(search, { target: { value: "任务日志" } });
  expect(within(dialog).getByText(/没找到相关功能/)).toBeVisible();
  fireEvent.change(search, { target: { value: "个人 Key" } });
  fireEvent.click(within(dialog).getByRole("option", { name: /我的 Agent/ }));
  expect(await screen.findByRole("heading", { name: /^我的 Agent/ })).toBeVisible();
});

it("opens task logs from the audit with the right task and can refine by log level", async () => {
  window.history.replaceState(null, "", "/?view=evolution-audit");
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "查执行日志" }));
  expect(await screen.findByText("模型输出未通过校验")).toBeVisible();
  expect(screen.getByLabelText("任务 ID")).toHaveValue("evolve:known");
  expect(new URLSearchParams(window.location.search).get("task_log_id")).toBe("evolve:known");
  const requests = () => vi.mocked(api).mock.calls.map(([path]) => path)
    .filter(path => path.startsWith("/api/operations/task-logs?"))
    .map(path => new URL(path, window.location.href).searchParams);
  expect(requests().pop()?.get("task_id")).toBe("evolve:known");
  fireEvent.change(screen.getByLabelText("级别"), { target: { value: "error" } });
  fireEvent.click(screen.getByRole("button", { name: "查询日志" }));
  expect(await screen.findByText("模型输出未通过校验")).toBeVisible();
  expect(requests().pop()?.get("level")).toBe("error");
});

it("opens active task details in the workbench and keeps candidate navigation for pending work", async () => {
  window.history.replaceState(null, "", "/");
  state.openCandidates = [
    { job_id: "to-review-id", skill_name: "camera-direction", review_status: "open" },
    { job_id: "candidate-r1", skill_name: "film-production", review_status: "validating" },
  ];
  state.activeJobs = [
    { job_id: "running-id", kind: "skill.validate", category: "skill", status: "running", attempt: 1 },
  ];
  render(<App />);
  const main = await screen.findByRole("main");
  expect(within(main).getByRole("heading", { name: "工作台" })).toBeVisible();
  const row = await within(main).findByRole("button", { name: /候选验证/ });
  expect(within(main).getByRole("region", { name: "待处理" })).toHaveTextContent("camera-direction");
  expect(within(main).getByRole("region", { name: "运行中" })).toContainElement(row);
  fireEvent.click(row);
  const details = screen.getByRole("dialog", { name: "候选验证" });
  expect(await within(details).findByText("2 / 4 个用例已处理")).toBeVisible();
  expect(window.location.search).not.toMatch(/view=(candidates|evolution-audit)/);
  fireEvent.click(within(details).getByRole("button", { name: "关闭运行详情" }));
  fireEvent.click(within(main).getByRole("button", { name: /camera-direction/ }));
  expect(await screen.findByText("to-review-id")).toBeVisible();
  expect(window.location.search).toContain("view=candidates&candidate=to-review-id");
  expect(vi.mocked(api).mock.calls.every(([, options]) => !options?.method || options.method === "GET")).toBe(true);
});

it("opens the calendar from the workbench and routes a publication to its candidate", async () => {
  window.history.replaceState(null, "", "/");
  state.calendarCandidate = {
    job_id: "calendar-candidate", skill_name: "camera-direction", review_status: "published",
    base_version: 4, created_at: new Date().toISOString(), decided_at: new Date().toISOString(),
    decision: { version: 5 },
  };
  render(<App />);
  const main = await screen.findByRole("main");
  fireEvent.click(within(main).getByRole("button", { name: "进化日历" }));
  expect(within(main).getByRole("heading", { name: "进化日历" })).toBeVisible();
  fireEvent.change(within(main).getByLabelText("筛选日程类型"), { target: { value: "publication" } });
  fireEvent.click(await within(main).findByRole("button", { name: /camera-direction.*已发布版本 v5/ }));
  expect(await screen.findByText("calendar-candidate")).toBeVisible();
  expect(window.location.search).toContain("view=publications&candidate=calendar-candidate");
});

it("opens a finished experience from the calendar with its saved process expanded, without navigating away", async () => {
  window.history.replaceState(null, "", "/?view=evolution-calendar");
  state.calendarJobs = [{
    job_id: "finished-experience", kind: "skill.experience", category: "experience",
    status: "succeeded", subject: "镜头经验批次", attempt: 1, created_at: new Date().toISOString(),
  }];
  render(<App />);
  const card = await screen.findByRole("button", { name: /镜头经验批次/ });
  fireEvent.click(card);
  const drawer = screen.getByRole("dialog", { name: "经验提炼与归并" });
  expect(await within(drawer).findByText("最终结果")).toBeVisible();
  expect(within(drawer).getByRole("link", { name: "查看候选产出" })).toHaveAttribute(
    "href", "?view=candidates&candidate=generated-candidate&tenant=default",
  );
  expect(new URLSearchParams(window.location.search).get("view")).toBe("evolution-calendar");
  fireEvent.click(within(drawer).getByRole("button", { name: "关闭运行详情" }));
  expect(screen.queryByRole("dialog", { name: "经验提炼与归并" })).not.toBeInTheDocument();
});

it("opens yesterday's saved report and only reads it on refresh or date changes", async () => {
  window.history.replaceState(null, "", "/?view=home");
  vi.setSystemTime(new Date("2026-12-05T16:01:00Z")); // Beijing is already December 6.
  render(<App />);
  const main = await screen.findByRole("main");
  fireEvent.click(within(main).getByRole("button", { name: "进化日报" }));
  expect(await screen.findByText("归并后候选 · 1")).toBeVisible();
  expect(screen.getByLabelText("日报日期")).toHaveValue("2026-12-05");
  expect(new URLSearchParams(window.location.search).get("view")).toBe("daily-evolution-report");
  expect(screen.getByRole("button", { name: "导出 HTML" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "刷新" }));
  expect(await screen.findByText("归并后候选 · 1")).toBeVisible();
  fireEvent.change(screen.getByLabelText("日报日期"), { target: { value: "2025-08-04" } });
  expect(await screen.findByText("这一天没有已保存的日报。")).toBeVisible();
  expect(screen.getByRole("button", { name: "导出 HTML" })).toBeDisabled();
  expect(new URLSearchParams(window.location.search).get("report_day")).toBe("2025-08-04");
  const calls: Parameters<typeof api>[] = vi.mocked(api).mock.calls;
  const requests = calls.filter(([path]) => path.startsWith("/api/skill-evolution/daily-report"));
  expect(requests.map(([path, init]) => [path, init?.method ?? "GET"])).toEqual([
    ["/api/skill-evolution/daily-report?day=2026-12-05", "GET"],
    ["/api/skill-evolution/daily-report?day=2026-12-05", "GET"],
    ["/api/skill-evolution/daily-report?day=2025-08-04", "GET"],
  ]);
});

describe("login restoration", () => {
  it.each([false, undefined])("hides public registration when not explicitly enabled: %s", async (enabled) => {
    vi.mocked(api).mockResolvedValueOnce({
      authenticated: false, needs_setup: false, self_registration_enabled: enabled,
    });
    render(<App />);
    expect(await screen.findByRole("button", { name: "登录" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "新用户注册" })).not.toBeInTheDocument();
    expect(screen.getByText("当前不开放自主注册，请联系管理员开通账号。")).toBeVisible();
    fireEvent.change(screen.getByPlaceholderText("admin"), { target: { value: "alice" } });
    fireEvent.change(screen.getByPlaceholderText("请输入密码"), { target: { value: "test-password" } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));
    expect(await screen.findByRole("navigation", { name: "主导航" })).toBeVisible();
    expect(api).toHaveBeenCalledWith("/api/auth/login", expect.objectContaining({ method: "POST" }));
  });

  it("shows the registration form when enabled", async () => {
    vi.mocked(api).mockResolvedValueOnce({
      authenticated: false, needs_setup: false, self_registration_enabled: true,
    });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "新用户注册" }));
    expect(screen.getByRole("button", { name: "注册并登录" })).toBeVisible();
    expect(screen.getByPlaceholderText("请再次输入密码")).toBeVisible();
  });

  it.each([
    new Error("请求超时（60s），稍后自动重试"),
    Object.assign(new Error("service busy"), { status: 503 }),
  ])("allows retrying a failed status check without showing the login form: %s", async (error) => {
    vi.mocked(api).mockRejectedValueOnce(error);
    render(<App />);

    const retry = await screen.findByRole("button", { name: "重试" });
    expect(screen.queryByPlaceholderText("请输入密码")).not.toBeInTheDocument();
    fireEvent.click(retry);
    expect(await screen.findByRole("navigation", { name: "主导航" })).toBeVisible();
  });

  it("automatically restores login when the status endpoint recovers", async () => {
    vi.useFakeTimers();
    vi.mocked(api).mockRejectedValueOnce(new Error("Failed to fetch"));
    await act(async () => { render(<App />); });
    expect(screen.getByRole("button", { name: "重试" })).toBeVisible();
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(screen.getByRole("navigation", { name: "主导航" })).toBeVisible();
  });

  it("shows login when the server confirms the session is absent", async () => {
    vi.mocked(api).mockResolvedValueOnce({ authenticated: false, needs_setup: false });
    render(<App />);
    expect(await screen.findByPlaceholderText("请输入密码")).toBeVisible();
    expect(screen.queryByRole("button", { name: "重试" })).not.toBeInTheDocument();
  });
});

describe("original console functionality", () => {
  it("restores the selected settings page after leaving an experience link and refreshing", async () => {
    window.history.replaceState(null, "", "/?view=experience-library&tenant=default");
    let app = render(<App />);
    const nav = () => screen.findByRole("navigation", { name: "主导航" });
    const navigation = await nav();
    openSettings(navigation);
    fireEvent.click(within(navigation).getByRole("button", { name: "进化设置" }));
    fireEvent.click(screen.getByRole("button", { name: "进化模型" }));
    app.unmount();
    app = render(<App />);
    expect(await screen.findByText("model-body")).toBeVisible();

    openGroup(await nav(), "运行与审计");
    fireEvent.click(within(await nav()).getByRole("button", { name: "进化审计" }));
    app.unmount();
    render(<App />);
    expect(await screen.findByText("audit-body")).toBeVisible();
    expect(new URLSearchParams(window.location.search).get("tenant")).toBe("default");
  });

  it.each([
    ["?view=dashboard&tab=candidates&candidate=legacy-id", "review-body", "candidates"],
    ["?view=dashboard&tab=filter", "filter-body", "filter-audit"],
    ["?view=dashboard&tab=audit", "audit-body", "evolution-audit"],
  ])("keeps legacy bookmarks working: %s", async (query, body, view) => {
    window.history.replaceState(null, "", `/${query}`);
    render(<App />);
    if (view === "candidates") expect(await screen.findByText("legacy-id")).toBeVisible();
    else expect(await screen.findByText(body)).toBeVisible();
    expect(new URLSearchParams(window.location.search).get("view")).toBe(view);
  });

  it.each([
    ["datasource", "session-settings", "sources", "datasource-body"],
    ["model", "evolution-settings", "models", "model-body"],
    ["prompt-studio", "evolution-settings", "pipeline", "evolution-body-true"],
    ["members", "tenant-settings", "current", "members-body"],
    ["users", "tenant-settings", "users", "users-body"],
    ["tenants", "tenant-settings", "tenants", "tenants-body"],
  ])("opens old settings bookmarks in their matching section: %s", async (legacy, view, tab, body) => {
    window.history.replaceState(null, "", `/?view=${legacy}`);
    render(<App />);
    expect(await screen.findByText(body)).toBeVisible();
    const location = new URLSearchParams(window.location.search);
    expect(location.get("view")).toBe(view);
    expect(location.get("settings_tab")).toBe(tab);
  });

  it.each([false, true])("shows only three settings entries with customer_mode=%s", async (mode) => {
    state.customerMode = mode;
    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "主导航" });
    await within(navigation).findByRole("button", { name: "Skills" });
    expect(within(navigation).getByRole("button", { name: "设置" })).toHaveAttribute("aria-expanded", "false");
    expect(within(navigation).queryByRole("button", { name: "进化设置" })).not.toBeInTheDocument();
    openSettings(navigation);
    for (const name of ["工作台", "会话", "候选", "发布历史", "接入中心", "进化设置", "租户与用户",
      "Skills", "记忆库", "资源库", "运行与审计", "技能挖掘"]) {
      expect(within(navigation).getByRole("button", { name })).toBeVisible();
    }
    expect(within(within(navigation).getByRole("region", { name: "设置" })).getAllByRole("button")).toHaveLength(3);
    await screen.findByRole("button", { name: /租户切换/ });
    expect(document.querySelector("aside")?.textContent).toContain("当前租户");
    expect(within(screen.getByRole("main")).getByRole("heading", { name: "会话" })).toBeVisible();
  });

  it("keeps the workbench focused and opens OpenViking assets from the sidebar", async () => {
    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "主导航" });
    fireEvent.click(within(navigation).getByRole("button", { name: "Skills" }));
    expect(screen.getByRole("tab", { name: "版本" })).toHaveAttribute("aria-selected", "true");
    expect(within(navigation).queryByRole("button", { name: "实验工作台" })).not.toBeInTheDocument();
    expect(within(navigation).getByRole("button", { name: "数据集" })).toBeVisible();
    fireEvent.mouseDown(screen.getByRole("tab", { name: "实验" }), { button: 0 });
    expect(await screen.findByText("skill-workbench-body")).toBeVisible();
    expect(screen.queryByText("skill-lab-body")).toBeNull();
    expect(screen.queryByText("memory-lab-body")).toBeNull();
    expect(screen.queryByText("team-only-replacement")).toBeNull();
    fireEvent.click(within(navigation).getByRole("button", { name: "记忆库" }));
    expect(await screen.findByText("memory-library-body")).toBeVisible();
    fireEvent.click(within(navigation).getByRole("button", { name: "资源库" }));
    expect(await screen.findByText("resources-library-body")).toBeVisible();
    openGroup(navigation, "运行与审计");
    fireEvent.click(within(navigation).getByRole("button", { name: "平台资产" }));
    expect(await screen.findByText("platform-assets-body")).toBeVisible();
  });

  it("groups the published Skill experience browser under Agent context", async () => {
    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "主导航" });
    const context = within(navigation).getByRole("region", { name: "Agent 上下文" });
    for (const label of ["Skills", "记忆库", "经验库", "资源库"]) {
      expect(within(context).getByRole("button", { name: label })).toBeVisible();
    }
    expect(within(navigation).queryByText("知识与方法")).not.toBeInTheDocument();
    expect(within(navigation).queryByRole("button", { name: "个人与团队资产" })).not.toBeInTheDocument();
  });

  it("switches settings inside the selected sidebar entry", async () => {
    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "主导航" });
    openSettings(navigation);
    for (const [label, subtab, body] of [
      ["租户与用户", "当前租户", "members-body"],
      ["进化设置", "进化模型", "model-body"],
      ["进化设置", "进化链路", "evolution-body-true"],
      ["接入中心", "数据源拉取", "datasource-body"],
    ]) {
      const item = within(navigation).getByRole("button", { name: label });
      fireEvent.click(item);
      fireEvent.click(screen.getByRole("button", { name: subtab }));
      expect(await screen.findByText(body)).toBeVisible();
      expect(item).toHaveAttribute("aria-current", "page");
      expect(screen.queryByText("dashboard-body")).not.toBeInTheDocument();
    }
  });

  it("keeps platform assets available without OpenViking", async () => {
    state.openVikingConfigured = false;
    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "主导航" });
    expect(
      await within(navigation).findByRole("button", { name: "Skills" }),
    ).toBeVisible();
    openSettings(navigation);
    openGroup(navigation, "运行与审计");
    expect(
      within(navigation).getByRole("button", { name: "平台资产" }),
    ).toBeVisible();
    fireEvent.click(within(navigation).getByRole("button", { name: "平台资产" }));
    expect(await screen.findByText("platform-assets-body")).toBeVisible();
    expect(within(navigation).getByRole("button", { name: "运行状态" })).toBeVisible();
    fireEvent.click(within(navigation).getByRole("button", { name: "进化设置" }));
    fireEvent.click(screen.getByRole("button", { name: "进化链路" }));
    expect(await screen.findByText("evolution-body-false")).toBeVisible();
  });

  it("opens the code workspace directly without requiring OpenViking", async () => {
    state.openVikingConfigured = false;
    window.history.replaceState(null, "", "/?view=workspace&skill_ref=demo&connection_id=ma-example");
    render(<App />);
    expect(await screen.findByText("skill-workbench-body")).toBeVisible();
    const params = new URLSearchParams(window.location.search);
    expect(params.get("view")).toBe("skills");
    expect(params.get("skill_tab")).toBe("experiment");
    expect(params.get("skill_ref")).toBe("demo");
    expect(params.get("connection_id")).toBe("ma-example");
    const navigation = screen.getByRole("navigation", { name: "主导航" });
    expect(within(navigation).getByRole("button", { name: "Skills" })).toBeVisible();
  });

  it("keeps platform assets independent when OpenViking is configured later", async () => {
    state.openVikingConfigured = false;
    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "主导航" });
    await within(navigation).findByRole("button", { name: "Skills" });
    openGroup(navigation, "运行与审计");

    fireEvent.click(within(navigation).getByRole("button", { name: "运行状态" }));
    fireEvent.click(await screen.findByRole("button", { name: "configure-openviking" }));

    expect(
      await within(navigation).findByRole("button", { name: "Skills" }),
    ).toBeVisible();
    expect(within(navigation).getByRole("button", { name: "平台资产" })).toBeVisible();
    expect(within(navigation).queryByText("未配置")).toBeNull();
  });

  it("keeps every admin entry visible outside the default tenant", async () => {
    state.tenantId = "account-a";
    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "主导航" });
    openSettings(navigation);
    openGroup(navigation, "运行与审计");
    for (const name of [
      "链路观测",
      "租户与用户",
      "进化设置",
      "接入中心",
      "运行状态", "日志查询",
    ]) {
      expect(within(navigation).getByRole("button", { name })).toBeVisible();
    }
  });

  it("retains member tools and hides both platform and tenant governance", async () => {
    state.tenantId = "account-a";
    state.role = "user";
    state.platform = false;
    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "主导航" });
    expect(within(navigation).getByRole("button", { name: "会话" })).toBeVisible();
    expect(within(navigation).getByRole("button", { name: "记忆库" })).toBeVisible();
    expect(within(navigation).getByRole("button", { name: "资源库" })).toBeVisible();
    expect(within(navigation).queryByRole("button", { name: "设置" })).not.toBeInTheDocument();
    fireEvent.click(within(navigation).getByRole("button", { name: "我的 Agent" }));
    expect(await screen.findByRole("button", { name: "生成个人 Key" })).toBeVisible();
    expect(screen.getByRole("link", { name: "下载 te-connect Skill" })).toBeVisible();
    expect(vi.mocked(api).mock.calls.some(([path]) => path.endsWith("/token"))).toBe(false);
    openGroup(navigation, "运行与审计");
    for (const name of ["链路观测", "租户与用户", "进化设置", "接入中心", "运行状态", "日志查询"]) {
      expect(within(navigation).queryByRole("button", { name })).not.toBeInTheDocument();
    }
  });

  it("shows platform controls without granting tenant governance", async () => {
    state.role = "user";
    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "主导航" });
    openSettings(navigation);
    fireEvent.click(within(navigation).getByRole("button", { name: "租户与用户" }));
    expect(screen.getByRole("button", { name: "平台 · 用户" })).toBeVisible();
    expect(within(screen.getByRole("navigation", { name: "本页设置" })).queryByRole("button", { name: "当前租户" })).not.toBeInTheDocument();
    expect(screen.queryByText("支持模式")).not.toBeInTheDocument();
  });

  it("shows tenant governance without granting platform controls", async () => {
    state.platform = false;
    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "主导航" });
    openSettings(navigation);
    fireEvent.click(within(navigation).getByRole("button", { name: "租户与用户" }));
    expect(screen.getByRole("button", { name: "当前租户" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "平台 · 用户" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("支持原因")).not.toBeInTheDocument();
  });

  it("does not mount business views without membership", async () => {
    state.membership = false;
    state.platform = false;
    state.role = "user";
    render(<App />);
    expect(await screen.findByText("尚未进入可访问的租户")).toBeVisible();
    expect(screen.queryByText("dashboard-body")).not.toBeInTheDocument();
    expect(screen.queryByText("skill-workbench-body")).not.toBeInTheDocument();
  });
});


describe("separate Skill and knowledge mining navigation", () => {
  it("keeps all mining entrypoints and routes mined candidates to the existing review page", async () => {
    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "主导航" });
    openGroup(navigation, "技能挖掘");
    fireEvent.click(await within(navigation).findByRole("button", { name: "挖掘总览" }));
    expect(await screen.findByText("skill-miner-overview")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "open-mining-sources" }));
    expect(screen.getByText("skill-miner-sources")).toBeVisible();
    fireEvent.click(within(navigation).getByRole("button", { name: "Skill 挖掘" }));
    expect(screen.getByText("skill-miner-jobs")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "open-mined-candidates" }));
    expect(screen.getByText("review-body")).toBeVisible();
    fireEvent.click(within(navigation).getByRole("button", { name: "知识库挖掘" }));
    expect(screen.getByText("knowledge-miner-body")).toBeVisible();
  });

  it.each(["mine-overview", "mine-sources", "mine-jobs"])("preserves direct links to %s", async (view) => {
    window.history.replaceState(null, "", `/?view=${view}`);
    render(<App />);
    expect(await screen.findByText(`skill-miner-${view.slice(5)}`)).toBeVisible();
  });

  it("requires OpenViking before mounting a Skill mining page", async () => {
    state.openVikingConfigured = false;
    window.history.replaceState(null, "", "/?view=mine-jobs");
    render(<App />);
    expect(await screen.findByText("该功能需要先连接 OpenViking")).toBeVisible();
    expect(screen.queryByText("skill-miner-jobs")).not.toBeInTheDocument();
  });

  it("hides every mining entry and blocks direct links for ordinary tenant members", async () => {
    state.role = "user";
    state.platform = false;
    window.history.replaceState(null, "", "/?view=mine-jobs");
    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "主导航" });
    for (const name of ["挖掘总览", "知识源", "Skill 挖掘", "知识库挖掘"]) {
      expect(within(navigation).queryByRole("button", { name })).not.toBeInTheDocument();
    }
    expect(screen.getByText("当前身份无权管理此页面")).toBeVisible();
    expect(screen.queryByText("skill-miner-jobs")).not.toBeInTheDocument();
  });

  it.each([
    { role: "user", tenant_role: "tenant_admin", platform_role: "user" },
    { role: "user", tenant_role: "member", platform_role: "platform_admin" },
  ])("uses current role fields for mining access: %j", async (user) => {
    vi.mocked(api).mockResolvedValueOnce({
      authenticated: true, active_tenant_id: "default", available_tenants: [], user: { id: "operator", ...user },
    });
    window.history.replaceState(null, "", "/?view=mine-jobs");
    render(<App />);
    expect(await screen.findByText("skill-miner-jobs")).toBeVisible();
  });
});

function openSettings(navigation: HTMLElement) {
  openGroup(navigation, "设置");
}

function openGroup(navigation: HTMLElement, name: string) {
  const button = within(navigation).getByRole("button", { name });
  if (button.getAttribute("aria-expanded") !== "true") fireEvent.click(button);
}
