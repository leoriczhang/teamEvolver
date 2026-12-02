// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
  vi.mocked(api).mockImplementation(async (path, options) => {
    if (path === "/api/skill-evolution/pipeline?module=prompt") return {
      nodes: stages.map(stage => ({ ...stage, kind: "llm", prompt_id: stage.id,
        parallel_group: "evidence_generation", branch: stage.id === "evolve_prompt" ? "prompt" : "dataset" })),
      edges: [],
    };
    if (path === "/api/skill-evolution/prompts?module=prompt") return { prompts: stages };
    if (path.startsWith("/api/skill-evolution/session-samples")) return { sessions: [{ session_id: "session-one" }] };
    if (path === "/api/skill-evolution/settings") return {
      revision: 11, evolve: { evolution_allowed_modules: ["skill"] },
      validation: { auto_evaluate: true, publish_mode: "manual" },
    };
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
