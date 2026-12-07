// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "@/api/client";
import EvolutionBatch from "./EvolutionBatch";

vi.mock("@/api/client", () => ({ api: vi.fn() }));
afterEach(() => { cleanup(); vi.resetAllMocks(); });

it("recounts when the submitted cycle finishes instead of subtracting a stale estimate", async () => {
  let complete = false;
  vi.mocked(api).mockImplementation(async path => {
    if (path.endsWith("/trigger")) return { job_id: "first" };
    if (path === "/api/jobs/first") { complete = true; return { status: "succeeded" }; }
    const eligible = complete ? 57 : 150;
    return { eligible, limit: 100, batch: Math.min(100, eligible), remaining: Math.max(0, eligible - 100), mode: "manual" };
  });
  render(<EvolutionBatch active revision={0} />);
  await screen.findByText("当前待处理 150 条");
  fireEvent.click(screen.getByRole("button", { name: "立即进化" }));
  expect(await screen.findByText("当前待处理 57 条")).toBeVisible();
  expect(screen.getByText(/上一轮已完成/)).toBeVisible();
});

it("distinguishes an unavailable count from an empty automatic batch", async () => {
  vi.mocked(api).mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce(
    { eligible: 0, limit: 12, batch: 0, remaining: 0, mode: "automatic" });
  render(<EvolutionBatch active revision={0} />);
  expect(await screen.findByText("未能读取待处理会话数量。")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "刷新数量" }));
  await screen.findByText("当前待处理 0 条");
  expect(screen.getByText(/自动模式会在满足条件时调度下一轮/)).toBeVisible();
  expect(screen.getByRole("button", { name: "立即进化" })).toBeDisabled();
});
