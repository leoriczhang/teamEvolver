// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ManagedAgentsView from "./ManagedAgentsView";
import ConnectionForm from "./ConnectionForm";
import CandidateTargets from "./CandidateTargets";
import { followMAJob } from "./api/client";
import ResourceBindings from "./ResourceBindings";
import PromptEvolution from "@/features/skills/PromptEvolution";

const mocks = vi.hoisted(() => ({ api: vi.fn() }));
vi.mock("@/api/client", () => ({
  api: mocks.api, tenantHeaders: () => new Headers(), getActiveTenantId: () => "",
}));
vi.mock("@/features/skills/workbench/CodeEditor", () => ({
  default: ({ value, onChange }: { value: string; onChange: (value: string) => void }) =>
    <textarea aria-label="System Prompt 编辑器" value={value} onChange={event => onChange(event.target.value)} />,
}));
const connection = {
  connection_id: "generic", revision: 2, enabled: true, status: "drift",
  config: { display_name: "笔记 MA", entry_agent_id: "root", environment_id: "env", default_user_id: "employee",
    ma_credential_configured: true, tenant_credential_configured: true, vault_ids: [], replay_vault_ids: [], runtime_binding: {} },
  detail: { managed_skill_count: 1, error: "drift: managed Skill changed externally" },
  sessions: [{ session_id: "business-session", record: {
    business_time: "2026-10-20T12:00:00Z", last_pulled_at: "2026-10-20T13:00:00Z", user_id: "employee" } }],
};
const resources = [{ kind: "agent", logical_name: "root", revision: 1, record: { name: "编辑", version: "2" } }];
describe("MA console", () => {
  afterEach(cleanup);
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.api.mockImplementation(async (path: string) => {
      if (path.includes("/resources?")) return { resources: path.includes("kind=agent") ? resources : [] };
      if (path.endsWith("/releases")) return { releases: [] };
      if (path.endsWith("/generic")) return connection;
      return { connections: [connection] };
    });
  });
  it("completes the first MA setup inline and enables only the opted-in evolution policy", async () => {
    let finishModel!: (value: { status: string }) => void;
    let finishDiscovery!: (value: { status: string }) => void;
    let created = false;
    let ready = false;
    const connected = () => ({ ...connection, status: ready ? "ready" : "discovering", detail: {} });
    const model = { model: "fixture-model", base_url: "https://ark.cn-beijing.volces.com/api/v3",
      api_key_present: true, temperature: 0.4, max_tokens: 8192, revision: 3 };
    const policy = { revision: 4, evolve: { evolution_trigger_mode: "manual" },
      validation: { auto_evaluate: false, publish_mode: "manual" } };
    mocks.api.mockImplementation(async (path: string, request?: RequestInit) => {
      if (path === "/api/model-settings") return model;
      if (path === "/api/model-settings/test") return { job_id: "model-check", status_url: "/api/jobs/model-check" };
      if (path === "/api/jobs/model-check") return new Promise(resolve => { finishModel = resolve; });
      if (path === "/api/skill-evolution/jobs/model-check/result") return { result: { ok: true, model: model.model } };
      if (path === "/api/jobs/new-ma") return new Promise(resolve => { finishDiscovery = resolve; });
      if (path === "/api/skill-evolution/settings") return request?.method === "PUT"
        ? { ...policy, revision: 5, evolve: { evolution_trigger_mode: "automatic" } } : policy;
      if (path.includes("/resources?")) return { resources: [] };
      if (path.endsWith("/releases")) return { releases: [] };
      if (path.endsWith("/generic")) return connected();
      if (path === "/api/ma/connections" && request?.method === "POST") {
        created = true;
        return { job_id: "new-ma", status_url: "/api/jobs/new-ma", connection: connected() };
      }
      return { connections: created ? [connected()] : [] };
    });

    render(<ManagedAgentsView active canManage onboardingUser={{ id: "admin", role: "admin" }} />);
    const create = screen.getByRole("button", { name: "新建连接" }) as HTMLButtonElement;
    expect(create.disabled).toBe(true);
    const testModel = await screen.findByRole("button", { name: "保存并测试分析模型" }) as HTMLButtonElement;
    await waitFor(() => expect(testModel.disabled).toBe(false));
    fireEvent.click(testModel);
    await waitFor(() => expect(finishModel).toBeTypeOf("function"));
    expect(create.disabled).toBe(true);
    await act(async () => finishModel({ status: "succeeded" }));
    await waitFor(() => expect(create.disabled).toBe(false));
    fireEvent.click(create);
    fireEvent.change(screen.getByLabelText("MA 平台"), { target: { value: "byteplus" } });
    for (const [label, value] of [
      ["连接名称", "首个 MA"], ["入口 Agent ID", "root"], ["MA Key", "fixture-ma-key"],
      ["当前租户 Key（tevt_）", "tevt_fixture-key"],
    ]) fireEvent.change(screen.getByLabelText(label), { target: { value } });
    fireEvent.click(screen.getByRole("button", { name: "保存并发现资源" }));
    await waitFor(() => expect(finishDiscovery).toBeTypeOf("function"));
    expect(screen.queryByRole("button", { name: "开启自动进化" })).toBeNull();
    await act(async () => { ready = true; finishDiscovery({ status: "succeeded" }); });
    const enable = await screen.findByRole("button", { name: "开启自动进化" });
    expect(mocks.api.mock.calls.filter(([path, request]) =>
      path === "/api/skill-evolution/settings" && request?.method === "PUT")).toHaveLength(0);
    fireEvent.click(enable);
    expect(await screen.findByText("自动进化已开启")).toBeTruthy();
    const write = mocks.api.mock.calls.find(([path, request]) =>
      path === "/api/skill-evolution/settings" && request?.method === "PUT");
    expect(JSON.parse(write?.[1].body)).toEqual({ revision: 4, evolve: { evolution_trigger_mode: "automatic" } });
  });
  it("shows drift, masked credentials and both business and pull times", async () => {
    const view = render(<ManagedAgentsView active canManage />);
    await screen.findByText("版本漂移");
    expect(await screen.findByText("drift: managed Skill changed externally")).toBeTruthy();
    expect(screen.getByText(/MA 凭证已配置/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "查看租户 Key" })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "会话采集" }));
    expect(screen.getByText("业务发生时间")).toBeTruthy();
    expect(screen.getByText("拉取时间")).toBeTruthy();
    expect(screen.getByText("business-session")).toBeTruthy();
    view.unmount();
  });
  it("keeps the details visible when the selected connection is clicked again", async () => {
    render(<ManagedAgentsView active canManage />);
    await screen.findByRole("heading", { name: "笔记 MA" });
    fireEvent.click(screen.getByRole("tab", { name: "会话采集" }));
    fireEvent.click(screen.getByRole("button", { name: /笔记 MA/ }));
    expect(screen.getByRole("heading", { name: "笔记 MA" })).toBeTruthy();
    expect(screen.getByText("business-session")).toBeTruthy();
  });
  it("shows the connection and its members while release history is still loading", async () => {
    let finishHistory!: () => void;
    mocks.api.mockImplementation(async (path: string) => {
      if (path.endsWith("/releases")) return new Promise(resolve => {
        finishHistory = () => resolve({ releases: [] });
      });
      if (path.includes("/resources?")) return { resources: path.includes("kind=agent") ? resources : [] };
      if (path.endsWith("/generic")) return connection;
      return { connections: [connection] };
    });
    render(<ManagedAgentsView active />);
    try {
      await waitFor(() => expect(finishHistory).toBeTypeOf("function"));
      expect(await screen.findByRole("heading", { name: "笔记 MA" })).toBeTruthy();
      expect(await screen.findByText("编辑")).toBeTruthy();
    } finally {
      finishHistory?.();
    }
  });
  it("keeps member access read only", async () => {
    const view = render(<ManagedAgentsView active />);
    await screen.findByText("版本漂移");
    expect(screen.queryByText("新建连接")).toBeNull();
    expect(screen.queryByText("暂停")).toBeNull();
    expect(screen.queryByText("补采会话")).toBeNull();
    expect(screen.queryByRole("button", { name: "查看租户 Key" })).toBeNull();
    expect(screen.queryByRole("tab", { name: "System Prompt 进化" })).toBeNull();
    view.unmount();
  });
  it("reviews one baseline and publishes the checked edits together with manual changes", async () => {
    const ordinary = mocks.api.getMockImplementation()!;
    const sha = "a".repeat(64);
    const original = "发送结果\n保留原件";
    const combined = "检查文件后发送结果\n保留原件\n只发最终版";
    const edit = { id: "verify", before: "发送结果", after: "检查文件后发送结果", reason: "避免空回复",
      start: 0, end: 4, sources: [], evidence: [{ session_id: "source-a", quote: "没收到文件" }] };
    const other = { ...edit, id: "other", after: "附带进度", reason: "补进度回复" };
    let published = false;
    mocks.api.mockImplementation(async (path: string, options?: RequestInit) => {
      if (path.endsWith("/prompt-evolution/publish")) {
        expect(JSON.parse(String(options?.body))).toEqual({
          base_version: "7", base_sha256: sha, selected_changes: ["verify"],
          manual_system: original + "\n只发最终版", reviewed_system: combined,
        });
        published = true;
        return { job_id: "published-job" };
      }
      return path.endsWith("/prompt-evolution/workspace") ? {
        baseline: { id: "root", version: published ? "8" : "7", sha256: published ? "b".repeat(64) : sha,
          system: published ? combined : original },
        groups: published ? [] : [{ start: 0, end: 4, first_line: 1, last_line: 1, edits: [edit, other] }],
        generation: null, normalization_template: "## 职责与交付",
        publications: published ? [{ job_id: "published-job", status: "succeeded", created_at: "2026-10-20T13:00:00Z",
          result: { status: "published", base_version: "7", published_version: "8", publisher: "admin",
            validation_status: "not_run", content_source: "te_evolution_and_manual" } }] : [],
      } : ordinary(path);
    });
    const ma = render(<ManagedAgentsView active canManage />);
    await screen.findByRole("tab", { name: "成员与 Skill" });
    expect(screen.queryByRole("tab", { name: "System Prompt 进化" })).toBeNull();
    ma.unmount();
    render(<PromptEvolution active />);
    const editor = await screen.findByRole("textbox", { name: "System Prompt 编辑器" });
    expect((editor as HTMLTextAreaElement).value).toBe(original);
    expect(screen.getAllByText("v7 合并候选")).toHaveLength(1);
    fireEvent.click(screen.getByText("2 条建议修改同一区域"));
    fireEvent.click(screen.getByRole("checkbox", { name: "采纳：避免空回复" }));
    expect((screen.getByRole("checkbox", { name: "采纳：补进度回复" }) as HTMLInputElement).disabled).toBe(true);
    const publish = screen.getByRole("button", { name: "统一发布" }) as HTMLButtonElement;
    fireEvent.change(editor, { target: { value: "先回一条消息\n保留原件" } });
    expect(publish.disabled).toBe(true);
    fireEvent.change(editor, { target: { value: original + "\n只发最终版" } });
    expect(screen.getByText("待发布合并预览")).toBeTruthy();
    fireEvent.click(publish);
    expect(await screen.findByText("已发布 v8")).toBeTruthy();
    expect(screen.getByText(/回放：未运行.*发布人：admin/)).toBeTruthy();
    expect((screen.getByRole("textbox", { name: "System Prompt 编辑器" }) as HTMLTextAreaElement).value).toBe(combined);
  });
  it("distinguishes configuration readiness from execution and discloses custom tools", async () => {
    const value = { ...connection, detail: { replay_capability: {
      supported: true, assessment: "configuration_only", custom_tool_names: ["render_video"],
    } } };
    mocks.api.mockImplementation(async (path: string) => {
      if (path.includes("/resources?")) return { resources: [] };
      if (path.endsWith("/releases")) return { releases: [] };
      if (path.endsWith("/generic")) return value;
      return { connections: [value] };
    });
    const view = render(<ManagedAgentsView active />);
    expect(await screen.findByText("配置检查通过")).toBeTruthy();
    expect(screen.getByText(/配置检查不代表回放验证通过/)).toBeTruthy();
    expect(screen.getByText(/自定义工具执行器尚未接入：render_video/)).toBeTruthy();
    expect(screen.queryByText("可执行")).toBeNull();
    view.unmount();
  });
  it("enables replay without manual resource IDs and follows resource preparation", async () => {
    const job = { job_id: "prepare", status_url: "/api/jobs/prepare" };
    mocks.api.mockResolvedValue(job);
    const saved = vi.fn();
    const disabled = { ...connection, config: { ...connection.config, replay_enabled: false } };
    const view = render(<ConnectionForm connection={disabled as any} onClose={() => {}} onSaved={saved} />);
    expect((screen.getByLabelText("MA Key（留空保留）") as HTMLInputElement).value).toBe("");
    expect((screen.getByLabelText("租户 Key（留空保留）") as HTMLInputElement).value).toBe("");
    fireEvent.click(screen.getByLabelText("启用隔离 MA True Replay"));
    expect(screen.getByText("保存后自动读取来源配置")).toBeTruthy();
    expect(screen.queryByLabelText("回放 Environment ID")).toBeNull();
    expect(screen.queryByLabelText("回放 Vault ID（逗号分隔）")).toBeNull();
    fireEvent.submit(screen.getByText("保存配置").closest("form")!);
    await waitFor(() => expect(saved).toHaveBeenCalledWith(job));
    const body = JSON.parse(mocks.api.mock.calls[0][1].body);
    expect(body.replay_enabled).toBe(true);
    expect(body.replay_environment_id).toBe("");
    expect(body.replay_vault_ids).toEqual([]);
    expect(screen.queryByRole("alert")).toBeNull();
    view.unmount();
  });
  it("shows source references read only and explains native Session isolation", () => {
    const value = { ...connection, config: { ...connection.config, replay_enabled: true },
      detail: { replay_resources: { status: "ready", environment_id: "env-source",
        vault_ids: ["vlt-source"] } } };
    const view = render(<ConnectionForm connection={value as any} onClose={() => {}} onSaved={() => {}} />);
    expect(screen.getByText("env-source")).toBeTruthy();
    expect(screen.getByText("vlt-source")).toBeTruthy();
    expect(screen.getByText(/两个独立 Session 中执行相同任务，仅替换目标 Skill/)).toBeTruthy();
    expect(screen.queryByDisplayValue("env-source")).toBeNull();
    view.unmount();
  });
  it("allows clearing an unverified default owner", async () => {
    mocks.api.mockResolvedValue(connection);
    const view = render(<ConnectionForm connection={connection as any} onClose={() => {}} onSaved={() => {}} />);
    const field = screen.getByLabelText("默认归属用户 ID（可选）") as HTMLInputElement;
    expect(field.required).toBe(false);
    fireEvent.change(field, { target: { value: "" } });
    fireEvent.submit(screen.getByText("保存配置").closest("form")!);
    await waitFor(() => expect(mocks.api).toHaveBeenCalled());
    const request = JSON.parse(mocks.api.mock.calls[0][1].body);
    expect(request.default_user_id).toBe("");
    expect(request.expected_revision).toBe(2);
    view.unmount();
  });
  it("lets a new candidate choose target members and shows target verdict", async () => {
    const view = render(<CandidateTargets skillName="new-note" canManage
      matrix={{ generic: { status: "missing", accepted: false } }} />);
    await screen.findByText("笔记 MA");
    expect(screen.getByText("缺少独立验证")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("编辑"));
    fireEvent.click(screen.getByText("保存目标关联"));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith(
      "/api/ma/connections/generic/resources/new-note/bindings",
      expect.objectContaining({ method: "PUT", body: JSON.stringify({ expected_revision: 0, agent_ids: ["root"] }) }),
    ));
    view.unmount();
  });
  it("follows accepted jobs and surfaces failure without resubmitting", async () => {
    mocks.api.mockResolvedValue({ status: "failed", error_code: "ma_validation_failed" });
    const status = vi.fn();
    await expect(followMAJob({ job_id: "job", status_url: "/api/jobs/job" }, new AbortController().signal, status))
      .rejects.toThrow("ma_validation_failed");
    expect(status).toHaveBeenCalledWith("failed");
    expect(mocks.api).toHaveBeenCalledTimes(1);
  });
  it.each(["succeeded", "failed"])("waits for the native binding job: %s", async status => {
    let finish!: (value: unknown) => void;
    mocks.api.mockImplementation(async (path: string) => {
      if (path.endsWith("/bindings")) return { job_id: "binding", status_url: "/api/jobs/binding" };
      if (path === "/api/jobs/binding") return new Promise(resolve => { finish = resolve; });
      throw new Error(path);
    });
    const saved = vi.fn();
    const view = render(<ResourceBindings connectionId="generic" canManage onSaved={saved}
      resources={[...resources, { kind: "skill", logical_name: "note", revision: 2,
        record: { id: "skill-note", latest_version: "1", agents: [], bound_versions: {} } }] as any} />);
    expect(screen.getByText("已发布，未挂载")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "编辑关联" }));
    fireEvent.click(screen.getByLabelText("编辑"));
    fireEvent.click(screen.getByRole("button", { name: "保存关联" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/api/jobs/binding", expect.anything()));
    expect(screen.getByRole("button", { name: "正在应用关联…" }).hasAttribute("disabled")).toBe(true);
    expect(saved).not.toHaveBeenCalled();
    finish({ status, error_code: status === "failed" ? "ma_validation_failed" : "" });
    if (status === "succeeded") await waitFor(() => expect(saved).toHaveBeenCalledTimes(1));
    else {
      expect((await screen.findByRole("alert")).textContent).toContain("ma_validation_failed");
      expect(saved).not.toHaveBeenCalled();
      expect(screen.getByText("已发布，未挂载")).toBeTruthy();
    }
    view.unmount();
  });
});
