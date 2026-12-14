// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import { runSkillCommand } from "@/features/skills/api/skillJobs";
import PromptStudioView from "./PromptStudioView";

vi.mock("@/api/client", () => ({ api: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toastErr: vi.fn(), toastOk: vi.fn() }));
vi.mock("@/features/skills/api/skillJobs", () => ({ runSkillCommand: vi.fn() }));
vi.mock("./ExecutionProfilePanel", () => ({
  default: ({ onChange }: { onChange: (id: string) => void }) => <div>
    <button onClick={() => onChange("agent-one")}>选择业务 Agent</button>
    <button onClick={() => onChange("agent-two")}>切换业务 Agent</button>
  </div>,
}));
vi.mock("@/features/replay/ReplayEvaluationSettings", () => ({
  default: () => <div>租户默认评判设置</div>,
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const stages = [
  { id: "evolve_prompt", label: "Prompt 候选编辑" },
  { id: "prompt_dataset_synthesis", label: "Prompt 测试集生成" },
];

function detail(id: string) {
  return {
    id, label: stages.find(stage => stage.id === id)?.label, default_prompt: `DEFAULT ${id}`,
    effective_prompt: `CURRENT ${id}`, temperature: 0.3, max_tokens: 16384,
    default_temperature: 0.3, default_max_tokens: 16384,
  };
}

function mockStudio(loadDetail = async (id: string) => detail(id)) {
  let settings = {
    revision: 11, evolve: {
      evolution_allowed_modules: ["skill"], evolution_trigger_mode: "manual", evolution_interval_seconds: 600,
    },
    validation: { auto_evaluate: true, publish_mode: "manual" },
  };
  vi.mocked(api).mockImplementation(async (path, options) => {
    if (path === "/api/skill-evolution/pipeline?module=prompt") return {
      nodes: stages.map(stage => ({ ...stage, kind: "llm", prompt_id: stage.id,
        parallel_group: "evidence_generation", branch: stage.id === "evolve_prompt" ? "prompt" : "dataset" })),
      edges: [],
    };
    if (path === "/api/skill-evolution/prompts?module=prompt") return { prompts: stages };
    if (path.startsWith("/api/skill-evolution/session-samples")) return { sessions: [{ session_id: "session-one" }] };
    if (path === "/api/skill-evolution/settings") {
      if (options?.method === "PUT") {
        const body = JSON.parse(String(options.body));
        settings = { ...settings, revision: settings.revision + 1, evolve: { ...settings.evolve, ...body.evolve } };
      }
      return settings;
    }
    if (path.startsWith("/api/skill-evolution/prompts/")) {
      const id = path.split("/").pop()!;
      return options?.method === "PUT" ? { ...detail(id), effective_prompt: JSON.parse(String(options.body)).prompt }
        : loadDetail(id);
    }
    if (path === "/api/skill-evolution/trigger") return { job_id: "prompt-task" };
    throw new Error(`Unexpected request ${path}`);
  });
}

it("loads and edits the Prompt pipeline and triggers the selected business Agent", async () => {
  mockStudio();
  render(<PromptStudioView mode="prompt" active user={{ id: "admin", role: "admin" }} />);

  expect(await screen.findByText("Prompt 自进化链路")).toBeVisible();
  expect(await screen.findByDisplayValue("CURRENT evolve_prompt")).toBeVisible();
  expect(screen.queryByText("租户默认评判设置")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "立即进化" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "选择业务 Agent" }));
  fireEvent.click(screen.getByRole("button", { name: "立即进化" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/skill-evolution/trigger", expect.objectContaining({
    body: JSON.stringify({ allowed_modules: ["prompt"], execution_profile_id: "agent-one" }),
  })));

  fireEvent.change(screen.getByLabelText("当前阶段 System Prompt"), { target: { value: "REVISED PROMPT EDITOR" } });
  fireEvent.click(screen.getByRole("button", { name: "保存并生效" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/skill-evolution/prompts/evolve_prompt",
    expect.objectContaining({ method: "PUT", body: expect.stringContaining("REVISED PROMPT EDITOR") })));
  expect(await screen.findByDisplayValue("REVISED PROMPT EDITOR")).toBeVisible();
  expect(api).toHaveBeenCalledWith("/api/skill-evolution/pipeline?module=prompt");
  expect(api).not.toHaveBeenCalledWith("/api/skill-evolution/pipeline");
});

it("configures the shared automatic schedule independently of a manual Prompt run", async () => {
  mockStudio();
  render(<PromptStudioView mode="prompt" active user={{ id: "admin", role: "admin" }} />);
  await screen.findByDisplayValue("CURRENT evolve_prompt");
  fireEvent.click(screen.getByText("默认修改范围（含自动计划）"));
  const plan = screen.getByRole("group", { name: "后续任务默认允许修改的模块" });
  const planSkill = within(plan).getByRole("checkbox", { name: "Skill" });
  const planPrompt = within(plan).getByRole("checkbox", { name: "业务 Agent Prompt／上下文注入" });
  expect(planSkill).toBeChecked();
  expect(planPrompt).not.toBeChecked();

  fireEvent.change(screen.getByLabelText(/进化触发方式/), { target: { value: "automatic" } });
  fireEvent.change(screen.getByLabelText("自动触发间隔（秒）"), { target: { value: "1800" } });
  fireEvent.click(screen.getByRole("button", { name: "保存并生效" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/skill-evolution/settings", expect.objectContaining({
    method: "PUT",
    body: JSON.stringify({ revision: 11, evolve: { evolution_trigger_mode: "automatic", evolution_interval_seconds: 1800 },
      validation: {} }),
  })));
  expect(api).not.toHaveBeenCalledWith("/api/skill-evolution/prompts/evolve_prompt", expect.objectContaining({ method: "PUT" }));
  fireEvent.click(planPrompt);
  fireEvent.click(planSkill);
  expect(screen.getByRole("button", { name: "保存默认修改范围" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("后续任务默认执行配置 ID"), { target: { value: "scheduled-agent" } });
  fireEvent.click(screen.getByRole("button", { name: "保存默认修改范围" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/skill-evolution/settings", expect.objectContaining({
    body: JSON.stringify({ revision: 12, evolve: { evolution_allowed_modules: ["prompt"], evolution_execution_profile_id: "scheduled-agent" } }),
  })));
  fireEvent.click(screen.getByRole("button", { name: "选择业务 Agent" }));
  fireEvent.click(screen.getByRole("button", { name: "立即进化" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/skill-evolution/trigger", expect.objectContaining({
    body: JSON.stringify({ allowed_modules: ["prompt"], execution_profile_id: "agent-one" }),
  })));
});

it("retains the selected Prompt stage when an earlier detail request finishes late", async () => {
  let completeFirst: (value: ReturnType<typeof detail>) => void = () => {};
  mockStudio(id => id === "evolve_prompt" ? new Promise(resolve => { completeFirst = resolve; })
    : Promise.resolve(detail(id)));
  render(<PromptStudioView mode="prompt" active user={{ id: "admin", role: "admin" }} />);

  const buttons = await screen.findAllByRole("button", { name: /Prompt 测试集生成/ });
  fireEvent.click(buttons[0]);
  expect(await screen.findByDisplayValue("CURRENT prompt_dataset_synthesis")).toBeVisible();
  completeFirst(detail("evolve_prompt"));
  await waitFor(() => expect(screen.getByLabelText("当前阶段 System Prompt"))
    .toHaveValue("CURRENT prompt_dataset_synthesis"));
  expect(screen.queryByDisplayValue("CURRENT evolve_prompt")).not.toBeInTheDocument();
});

it("refreshes the shared schedule on return without replacing the stage draft", async () => {
  mockStudio();
  const studio = (active: boolean) => <PromptStudioView mode="prompt" active={active} user={{ id: "admin", role: "admin" }} />;
  const { rerender } = render(studio(true));
  await screen.findByDisplayValue("CURRENT evolve_prompt");
  fireEvent.change(screen.getByLabelText("当前阶段 System Prompt"), { target: { value: "unsaved stage draft" } });
  fireEvent.change(screen.getByPlaceholderText("留空继承全局模型"), { target: { value: "unsaved-model" } });
  rerender(studio(false));
  await api("/api/skill-evolution/settings", { method: "PUT", body: JSON.stringify({
    evolve: { evolution_trigger_mode: "automatic", evolution_interval_seconds: 2400 },
  }) });
  rerender(studio(true));
  await waitFor(() => expect(screen.getByLabelText("自动触发间隔（秒）")).toHaveValue(2400));
  expect(screen.getByLabelText(/进化触发方式/)).toHaveValue("automatic");
  expect(screen.getByLabelText("当前阶段 System Prompt")).toHaveValue("unsaved stage draft");
  expect(screen.getByPlaceholderText("留空继承全局模型")).toHaveValue("unsaved-model");
});

it("binds a stage test to its business Agent and clears late results after switching Agents", async () => {
  mockStudio();
  let finishTest: (value: unknown) => void = () => {};
  vi.mocked(runSkillCommand).mockReturnValueOnce(new Promise(resolve => { finishTest = resolve; }));
  render(<PromptStudioView mode="prompt" active user={{ id: "admin", role: "admin" }} />);
  await screen.findByDisplayValue("CURRENT evolve_prompt");
  fireEvent.click(screen.getByRole("button", { name: "选择业务 Agent" }));
  fireEvent.change(screen.getByLabelText("阶段测试 Session"), { target: { value: "session-one" } });
  fireEvent.click(screen.getByRole("button", { name: "用当前编辑内容测试" }));
  expect(runSkillCommand).toHaveBeenCalledWith("/api/skill-evolution/prompts/evolve_prompt/test", expect.objectContaining({
    body: JSON.stringify({ session_id: "session-one", prompt: "CURRENT evolve_prompt", execution_profile_id: "agent-one" }),
  }));

  fireEvent.click(screen.getByRole("button", { name: "切换业务 Agent" }));
  expect(screen.getByLabelText("阶段测试 Session")).toHaveValue("");
  finishTest({ system_prompt: "OLD AGENT RESULT", user_message: "original", output: "previous" });
  await waitFor(() => expect(screen.getByRole("button", { name: "用当前编辑内容测试" })).toBeDisabled());
  expect(screen.queryByText("OLD AGENT RESULT")).not.toBeInTheDocument();
});
