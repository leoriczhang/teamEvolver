// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import SkillConsolidation from "./SkillConsolidation";

const { command, api } = vi.hoisted(() => ({ command: vi.fn(), api: vi.fn() }));
vi.mock("@/api/client", () => ({ api }));
vi.mock("./api/skillJobs", () => ({ runSkillCommand: command }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it("explains the empty team catalog without offering a merge form", async () => {
  api.mockResolvedValue({ fingerprint: "empty", entries: [], connections: [], can_create_target: false });
  render(<SkillConsolidation onReady={vi.fn()} />);
  fireEvent.click(screen.getByText("归并 Skill"));
  expect(await screen.findByText(/团队库没有可参与归并的 Skill/)).toBeTruthy();
  expect(screen.queryByLabelText("保留入口")).toBeNull();
  expect(screen.queryByText("生成归并候选")).toBeNull();
});

it("keeps existing team destinations available but hides the new destination when unsupported", async () => {
  api.mockResolvedValue({ fingerprint: "mixed", can_create_target: false, connections: [], entries: [
    { name: "delivery", version: 1, revision: 0 },
    { name: "config-sync", version: 1, revision: 0 },
  ] });
  render(<SkillConsolidation onReady={vi.fn()} />);
  fireEvent.click(screen.getByText("归并 Skill"));
  expect(await screen.findByLabelText("保留入口")).toBeTruthy();
  expect(screen.getByRole("option", { name: "delivery" })).toBeTruthy();
  expect(screen.queryByRole("option", { name: "为共同任务命名新入口" })).toBeNull();
});

it("freezes mixed published and pending entries and opens the reviewable result", async () => {
  api.mockResolvedValue({ fingerprint: "reviewed", can_create_target: true, connections: [], entries: [
    { name: "proposal-review", version: 1, revision: 0 },
    { name: "config-sync", version: 0, revision: 2 },
  ] });
  command.mockResolvedValue({ candidate_id: "combined-r1" });
  const onReady = vi.fn();
  render(<SkillConsolidation onReady={onReady} />);
  fireEvent.click(screen.getByText("归并 Skill"));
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

it("opens the only MA connection when the team catalog is empty and submits in that connection", async () => {
  const connections = [{ id: "a2v", name: "Anything2Video" }];
  api.mockResolvedValueOnce({ entries: [], connections }).mockResolvedValueOnce({
    fingerprint: "native", can_create_target: false, connections, entries: [
      { name: "video-compose", version: 4, revision: 1 },
      { name: "video-post", version: 3, revision: 2 },
    ],
  });
  command.mockResolvedValue({ candidate_id: "merge-native" });
  const onReady = vi.fn();
  render(<SkillConsolidation onReady={onReady} />);
  fireEvent.click(screen.getByText("归并 Skill"));
  fireEvent.change(await screen.findByLabelText("保留入口"), { target: { value: "video-compose" } });
  expect(screen.getByRole("option", { name: "方舟 MA · Anything2Video" })).toBeTruthy();
  fireEvent.click(screen.getByLabelText(/video-post · 线上 v3 · 候选 r2/));
  fireEvent.change(screen.getByLabelText("归并理由"), { target: { value: "统一交付" } });
  fireEvent.click(screen.getByText("生成归并候选"));
  await waitFor(() => expect(onReady).toHaveBeenCalledWith("merge-native"));
  expect(command.mock.calls[0][0]).toBe("/api/skill-consolidation?connection_id=a2v");
  expect(JSON.parse(command.mock.calls[0][1].body)).toEqual({
    fingerprint: "native", target: "video-compose", sources: ["video-post"], reason: "统一交付",
  });
});
