// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import SkillConsolidation from "./SkillConsolidation";

const { command, api } = vi.hoisted(() => ({ command: vi.fn(), api: vi.fn() }));
vi.mock("@/api/client", () => ({ api }));
vi.mock("./api/skillJobs", () => ({ runSkillCommand: command }));
afterEach(cleanup);

it("freezes mixed published and pending entries and opens the reviewable result", async () => {
  api.mockResolvedValue({ fingerprint: "reviewed", entries: [
    { name: "proposal-review", version: 1, revision: 0 },
    { name: "config-sync", version: 0, revision: 2 },
  ] });
  command.mockResolvedValue({ candidate_id: "combined-r1" });
  const onReady = vi.fn();
  render(<SkillConsolidation onReady={onReady} />);
  fireEvent.click(screen.getByText("归并团队 Skill"));
  fireEvent.change(await screen.findByLabelText("保留入口"), { target: { value: "+" } });
  fireEvent.change(screen.getByLabelText("新入口名称"), { target: { value: "delivery" } });
  fireEvent.click(screen.getByLabelText(/proposal-review · 线上 v1/));
  fireEvent.click(screen.getByLabelText(/config-sync · 候选 r2/));
  fireEvent.change(screen.getByLabelText("归并理由"), { target: { value: "一个交付流程" } });
  fireEvent.click(screen.getByText("生成归并候选"));
  await waitFor(() => expect(onReady).toHaveBeenCalledWith("combined-r1"));
  expect(JSON.parse(command.mock.calls[0][1].body)).toEqual({
    fingerprint: "reviewed", target: "delivery", sources: ["proposal-review", "config-sync"], reason: "一个交付流程",
  });
});
