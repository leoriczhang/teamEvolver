// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import RunningTasks from "./RunningTasks";

vi.mock("@/api/client", () => ({
  api: vi.fn(),
  getActiveTenantId: () => "video-studio",
  tenantHeaders: (_: string, headers: HeadersInit) => new Headers(headers),
}));
const get = vi.mocked(api);

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  get.mockReset();
});

it("streams when progress is expanded and puts navigable sources below the run facts", async () => {
  let writer: ReadableStreamDefaultController<Uint8Array>;
  const stream = new ReadableStream<Uint8Array>({ start(controller) { writer = controller; } });
  const getStream = vi.fn(async () => new Response(stream, { headers: { "content-type": "text/event-stream" } }));
  vi.stubGlobal("fetch", getStream);
  const nativeId = "sesn-20261209120000-d3m0";
  get.mockImplementation(async path => {
    if (path.includes("/sources?")) return { total: 2, items: [
      { session_id: "archive-ark", native_session_id: nativeId, archived: true, title: "方舟里的源" },
      { session_id: "archive-te", archived: true, title: "仅归档的源" },
    ] };
    if (path.endsWith("/activity")) return { ...experience, source_count: 2 };
    return { jobs: [experience], has_more: false };
  });
  render(<RunningTasks refresh={0} />);
  fireEvent.click(await screen.findByRole("button", { name: /经验提炼/ }));
  const drawer = screen.getByRole("dialog");
  expect(getStream).not.toHaveBeenCalled();
  const progress = within(drawer).getByText("执行进度").closest("details")!;
  progress.open = true;
  fireEvent(progress, new Event("toggle"));
  await within(drawer).findByText("正在连接");

  const frames = [
    { status: "running", attempt: 1, events: [], truncated: false },
    { status: "succeeded", attempt: 1, events: [{ id: "window", step: "提炼窗口已完成", notes: 2 }], truncated: false },
  ].map(value => `data: ${JSON.stringify(value)}\n\n`).join("");
  const bytes = new TextEncoder();
  await act(async () => {
    writer!.enqueue(bytes.encode(frames.slice(0, 17)));
    writer!.enqueue(bytes.encode(frames.slice(17)));
    writer!.close();
  });
  expect(await within(drawer).findByText("2 条经验草稿")).toBeVisible();
  expect(within(drawer).getByText("记录已完结")).toBeVisible();

  const sources = within(drawer).getByText("来源会话").closest("details")!;
  expect(within(drawer).getByRole("region", { name: "运行信息" }).nextElementSibling).toBe(sources);
  sources.open = true;
  fireEvent(sources, new Event("toggle"));
  const [arkRow, archiveRow] = await within(sources).findAllByRole("listitem");
  expect(within(arkRow).getByRole("link", { name: "方舟会话" })).toHaveAttribute(
    "href", `https://console.volcengine.com/ark/region:cn-beijing/managed-agents/sessions/${nativeId}/view`,
  );
  expect(within(archiveRow).queryByRole("link", { name: "方舟会话" })).not.toBeInTheDocument();
  expect(within(archiveRow).getByRole("link", { name: "TE 归档" })).toHaveAttribute(
    "href", "?view=dashboard&session_ref=archive-te&tenant=video-studio",
  );
});

const replay = { job_id: "replay:1", kind: "dataset.run", category: "replay", status: "waiting_external", attempt: 1 };
const experience = { job_id: "experience:1", kind: "skill.experience", category: "experience", status: "running", attempt: 1 };

it("keeps the selected task open and updates its real progress and terminal status", async () => {
  vi.useFakeTimers();
  let ended = false;
  get.mockImplementation(async path => path.endsWith("/activity")
    ? { ...replay, status: ended ? "succeeded" : replay.status, total: 3, completed: ended ? 3 : 1,
      error_code: ended ? "" : "ma_replay_waiting" }
    : { jobs: ended ? [experience] : [replay, experience], has_more: false });

  await act(async () => { render(<RunningTasks refresh={0} />); });
  const url = window.location.href;
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: /数据集回放/ })); });
  const drawer = screen.getByRole("dialog");
  expect(within(drawer).getByText("等待 MA 回放返回")).toBeVisible();
  expect(within(drawer).getByRole("progressbar")).toHaveAttribute("value", "1");
  expect(window.location.href).toBe(url);

  ended = true;
  await act(async () => { await vi.advanceTimersByTimeAsync(15_000); });
  expect(within(drawer).getByText("执行结束")).toBeVisible();
  expect(within(drawer).getByRole("progressbar")).toHaveAttribute("value", "3");
  fireEvent.keyDown(drawer, { key: "Escape" });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /数据集回放/ })).not.toBeInTheDocument();
});

it("filters by task type and shows an indeterminate bar when only checkpoints exist", async () => {
  get.mockImplementation(async path => path.endsWith("/activity")
    ? { ...experience, subject: "Video Studio", source_count: 12, checkpoints: 2 }
    : { jobs: path.includes("category=experience") ? [experience] : [replay, experience], has_more: false });

  render(<RunningTasks refresh={0} />);
  fireEvent.click(screen.getByRole("button", { name: "查看全部任务" }));
  const drawer = screen.getByRole("dialog");
  fireEvent.click(within(drawer).getByRole("button", { name: "经验" }));
  fireEvent.click(await within(drawer).findByRole("button", { name: /经验提炼/ }));
  expect(await within(drawer).findByText("Video Studio")).toBeVisible();
  expect(within(drawer).getByText("2 个")).toBeVisible();
  expect(within(drawer).getByRole("progressbar")).not.toHaveAttribute("value");
  fireEvent.click(within(drawer).getByRole("button", { name: "全部任务" }));
  expect(within(drawer).getByRole("button", { name: "经验" })).toHaveAttribute("aria-pressed", "true");
  expect(within(drawer).queryByRole("button", { name: /数据集回放/ })).not.toBeInTheDocument();
});
