// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import WorkbenchStatistics from "./WorkbenchStatistics";

vi.mock("@/api/client", () => ({ api: vi.fn() }));
const get = vi.mocked(api);

afterEach(() => { cleanup(); get.mockReset(); });

it("opens matching evidence, preserves missing usage, and drills into a connection's daily ranking", async () => {
  const ago = new Date(Date.now() - 86_400_000);
  const day = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" }).format(ago);
  const session = { total: 3, skill: 1, experience: 1, retained: 1, no_output: 0, unverified_output: 1 };
  const used = { events: 2, sessions: 1 };
  get.mockImplementation(async path => {
    const url = new URL(path, "https://workbench.test");
    if (!url.pathname.endsWith("/details")) return {
      days: [{ day, sessions: { ...session, groups: { both: 1, skill_only: 0, experience_only: 0, neither: 1, unknown: 1 } },
        usage: { experience: used }, outputs: {} }],
      session_totals: session, usage_totals: { skill: { events: null, sessions: null }, experience: used },
      output_totals: { candidate: 1, experience: null, published: 0 },
      sources: [{ connection_id: "video", name: "Video Studio" }],
    };
    const q = url.searchParams;
    if (q.get("metric") === "unverified_output") return { items: [
      { title: "只有批次处理结果的会话", unverified_output: true },
    ] };
    if (q.get("view") === "sessions") return { items: [
      { session_id: "archive-one", source_id: "sesn-20260112000000-demo", title: "已经确认去向的会话",
        started_at: `${day}T07:00:00Z`, synchronized_at: `${day}T08:00:00Z` },
    ] };
    if (q.get("view") === "ranking") return { items: q.get("metric") === "experience" ? [
      { label: "旁白节奏", skill_name: "video-studio", asset_key: "exp:timing", connection_id: "video", ...used },
    ] : [] };
    return { items: [{ label: "旁白节奏", skill_name: "video-studio", version: 7, receipt_id: "result-one" }],
      trend: [{ day, ...used }] };
  });

  render(<WorkbenchStatistics refresh={0} navigate={vi.fn()} />);
  expect(await screen.findByText("所选范围没有可核验的事件")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: /已处理，沉淀待核对 1/ }));
  expect(await within(screen.getByRole("dialog")).findByText(/缺逐条产出凭证/)).toBeVisible();
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "关闭统计明细" }));
  fireEvent.click(screen.getByRole("button", { name: /确认均未进入/ }));
  let dialog = screen.getByRole("dialog");
  expect(await within(dialog).findByText("已经确认去向的会话")).toBeVisible();
  expect(within(dialog).getByRole("link", { name: "TE 归档" })).toHaveAttribute("href", expect.stringContaining("archive-one"));
  expect(within(dialog).getByRole("link", { name: "方舟会话" })).toHaveAttribute("href", expect.stringContaining("sesn-20260112000000-demo"));
  fireEvent.click(within(dialog).getByRole("button", { name: "关闭统计明细" }));
  fireEvent.change(screen.getByRole("combobox", { name: "统计连接" }), { target: { value: "video" } });
  fireEvent.click(await screen.findByRole("button", { name: /^经验$/ }));
  const chart = screen.getByRole("group", { name: "经验正文读取趋势" });
  fireEvent.click(within(chart).getByRole("button", { name: `${day}：2 条` }));
  fireEvent.click(await screen.findByRole("button", { name: /旁白节奏/ }));
  dialog = screen.getByRole("dialog");
  expect(await within(dialog).findByText(/回执 result-one/)).toBeVisible();
  expect(within(dialog).getByRole("button", { name: /2 次 \/ 1 会话/ })).toHaveAttribute("aria-pressed", "true");
  expect(get.mock.calls.some(([path]) => path.includes("view=usage") && path.includes(`day=${day}`)
    && path.includes("connection=video") && path.includes("asset=exp%3Atiming"))).toBe(true);
});

it("drills into a named Skill without restricting the evidence to one ranked source", async () => {
  const day = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" }).format(Date.now() - 86_400_000);
  const used = { events: 4, sessions: 2 };
  get.mockImplementation(async path => {
    const url = new URL(path, "https://workbench.test");
    const q = url.searchParams;
    if (!url.pathname.endsWith("/details")) return {
      days: [{ day, sessions: null, usage: { skill: used }, outputs: {} }],
      session_totals: {}, usage_totals: { skill: used, experience: {} }, output_totals: {},
      sources: [{ connection_id: "one", name: "来源一" }, { connection_id: "two", name: "来源二" }],
    };
    if (q.get("view") === "ranking") return { items: [{
      asset_key: "video", label: "video", skill_name: "video",
      ...(q.get("day") ? { connection_id: "one", source_count: 1 } : { connection_id: null, source_count: 2 }),
      ...used,
    }], has_more: true };
    if (q.get("asset") !== "video" || q.get("asset_connection")) return { items: [] };
    return { items: [
      { label: "video", skill_name: "video", connection_id: "one", event_id: "first" },
      ...(q.get("day") ? [] : [{ label: "video", skill_name: "video", connection_id: "two", event_id: "second" }]),
    ], trend: [{ day, ...used }] };
  });

  render(<WorkbenchStatistics refresh={0} navigate={vi.fn()} />);
  expect(await screen.findByRole("button", { name: /video 2 个来源/ })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: /查看完整榜单/ }));
  let dialog = screen.getByRole("dialog");
  fireEvent.click(await within(dialog).findByRole("button", { name: /事件明细/ }));
  expect(await within(dialog).findByText(/来源一 · 版本未确认/)).toBeVisible();
  expect(within(dialog).getByText(/来源二 · 版本未确认/)).toBeVisible();
  fireEvent.click(within(dialog).getByRole("button", { name: "关闭统计明细" }));

  const chart = screen.getByRole("group", { name: "Skill 调用趋势" });
  fireEvent.click(within(chart).getByRole("button", { name: `${day}：4 条` }));
  fireEvent.click(await screen.findByRole("button", { name: /video 来源一/ }));
  dialog = screen.getByRole("dialog");
  expect(await within(dialog).findByText(/来源一 · 版本未确认/)).toBeVisible();
  expect(within(dialog).getByRole("button", { name: /4 次 \/ 2 会话/ })).toHaveAttribute("aria-pressed", "true");
});
