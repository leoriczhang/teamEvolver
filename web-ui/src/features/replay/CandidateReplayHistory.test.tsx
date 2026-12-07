// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import CandidateReplayHistory from "./CandidateReplayHistory";

vi.mock("@/api/client", () => ({ api: vi.fn() }));
beforeEach(() => vi.mocked(api).mockReset());

it("opens a completed historical run with its pinned group, observed metrics and Ark links", async () => {
  const original = "sesn-20261204045921-whjivk28tq";
  const replay = "sesn-20261205091832-176z2lkfm4";
  const run = {
    run_id: "original-rsi", title: "RSI 播客", status: "evaluated", verdict: "accept",
    created_at: "2026-12-05T09:18:32Z",
    members: [{ skill_name: "video-studio", revision: 5 }, { skill_name: "video-compose", revision: 3 }],
  };
  vi.mocked(api).mockResolvedValueOnce({ runs: [run], has_more: false }).mockResolvedValueOnce({
    ...run, cases: [{ case_id: "rsi", title: "RSI 播客",
      baseline: { source: "original_session", session_id: original, interaction_turns: 4, tool_call_count: 72 },
      candidate: { session_id: replay, interaction_turns: 1, tool_call_count: 36, total_tokens: 1000 } }],
  });
  render(<CandidateReplayHistory active />);
  fireEvent.click(await screen.findByRole("button", { name: /RSI 播客/ }));
  expect(await screen.findByText("本次回放固定的候选技能 · 2 个")).toBeInTheDocument();
  expect(screen.getByText("r5")).toBeInTheDocument();
  expect(screen.getByText("r3")).toBeInTheDocument();
  const left = within(screen.getByRole("region", { name: "原会话" }));
  const right = within(screen.getByRole("region", { name: "候选回放" }));
  expect(left.getByText("72")).toBeInTheDocument();
  expect(left.getByText("不可用")).toBeInTheDocument();
  expect(right.getByText("36")).toBeInTheDocument();
  expect(left.getByRole("link")).toHaveAttribute("href", expect.stringContaining(`/sessions/${original}/view`));
  expect(right.getByRole("link")).toHaveAttribute("href", expect.stringContaining(`/sessions/${replay}/view`));
  fireEvent.click(screen.getByRole("button", { name: "返回回放记录" }));
  expect(screen.getByRole("button", { name: /RSI 播客/ })).toBeInTheDocument();
});
