// @vitest-environment jsdom
import { api } from "@/api/client";
import TaskLogsView from "@/features/operations/TaskLogsView";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("@/api/client", () => ({ api: vi.fn() }));
afterEach(cleanup);

it("distinguishes a local MA wait, an MA 429, model output, and legacy timeout uncertainty", async () => {
  const entry = { occurred_at: "2026-12-13T08:00:00Z", attempt: 1, level: "warning" };
  vi.mocked(api).mockResolvedValueOnce({ items: [
    { ...entry, id: "1", task_id: "local-ma", task_kind: "ma.collect", event: "worker.task_transition",
      details: { status: "retry_wait", reason: "defer", error_code: "ma_connection_busy" } },
    { ...entry, id: "2", task_id: "remote-ma", task_kind: "skill.validate", event: "ma.request_failed",
      details: { failure_origin: "ma_service", http_status: 429, reason: "rate_limited" } },
    { ...entry, id: "3", task_id: "model-output", task_kind: "skill.evolve", event: "model.output_invalid",
      details: { reason: "invalid_json" } },
    { ...entry, id: "4", task_id: "unknown-timeout", task_kind: "skill.evolve", event: "model.request_failed",
      details: { error_type: "TimeoutError" } },
    { ...entry, id: "5", task_id: "model-429", task_kind: "skill.validate", event: "model.request_failed",
      details: { failure_origin: "model_service", http_status: 429, reason: "rate_limited" } },
  ], next_cursor: null });
  render(<TaskLogsView />);
  await screen.findByText("local-ma");
  const row = (id: string) => within(screen.getByText(id).closest("summary")!);
  expect(row("local-ma").getByText("工程 · 本地等待")).toBeTruthy();
  expect(row("local-ma").getByText("等待同一 MA 连接上的其他任务（未发起 MA 请求）")).toBeTruthy();
  expect(row("local-ma").queryByText("警告")).toBeNull();
  expect(row("remote-ma").getByText("MA 服务")).toBeTruthy();
  expect(row("remote-ma").getByText("上游返回 HTTP 429（限流）")).toBeTruthy();
  expect(row("model-output").getByText("模型输出")).toBeTruthy();
  expect(row("unknown-timeout").getByText("来源待确认")).toBeTruthy();
  expect(row("model-429").getByText("模型服务")).toBeTruthy();
});
