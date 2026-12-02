// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup,fireEvent,render,screen } from "@testing-library/react";
import { afterEach,describe,expect,it,vi } from "vitest";

import EvolutionWorkspaceView from "@/features/skills/EvolutionWorkspaceView";

vi.mock("@/features/skills/PromptStudioView", () => ({
  default: ({ mode }: { mode?: "skill" | "prompt" }) => <div>{mode === "prompt"
    ? "prompt-evolution-content" : "skills-evolution-content"}</div>,
}));

vi.mock("@/features/memory/TeamMemoryView", () => ({
  default: () => <div>memory-evolution-content</div>,
}));

afterEach(cleanup);

describe("EvolutionWorkspaceView", () => {
  it("hides team Memory evolution until OpenViking is configured", () => {
    render(
      <EvolutionWorkspaceView
        active
        openVikingConfigured={false}
        user={{ id: "admin", role: "admin" }}
      />,
    );

    expect(screen.getByRole("tab", { name: "Skills 自进化" })).toBeVisible();
    expect(screen.queryByRole("tab", { name: "团队 Memory 自进化" })).not.toBeInTheDocument();
    expect(screen.queryByText("memory-evolution-content")).not.toBeInTheDocument();
  });

  it("shows team Memory evolution after OpenViking is configured", () => {
    render(
      <EvolutionWorkspaceView
        active
        openVikingConfigured
        user={{ id: "admin", role: "admin" }}
      />,
    );

    fireEvent.click(screen.getByRole("tab", { name: "团队 Memory 自进化" }));
    expect(screen.getByText("memory-evolution-content")).toBeVisible();
  });

  it("opens Prompt evolution independently of OpenViking configuration", () => {
    render(<EvolutionWorkspaceView active openVikingConfigured={false}
      user={{ id: "admin", role: "admin" }} />);

    expect(screen.getByText("skills-evolution-content")).toBeVisible();
    expect(screen.getByText("prompt-evolution-content")).not.toBeVisible();
    fireEvent.click(screen.getByRole("tab", { name: "Prompt 自进化" }));
    expect(screen.getByText("prompt-evolution-content")).toBeVisible();
    expect(screen.getByText("skills-evolution-content")).not.toBeVisible();
  });
});
