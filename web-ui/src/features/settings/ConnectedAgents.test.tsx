// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "@/api/client";
import ConnectedAgents from "./ConnectedAgents";

vi.mock("@/api/client", () => ({ api: vi.fn() }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it("groups connected agents under user folders and shows machines on expand", async () => {
  vi.mocked(api).mockResolvedValue({
    count: 5,
    agents: [
      { user_id: "zpk", display_name: "ZPK", tenant_role: "member", status: "active", runtime: "codex",
        username: "zhangpengkun", machine: "host-a", project: "team-evolver-oss", last_seen_at: "2026-12-16T12:00:00Z" },
      { user_id: "zpk", display_name: "ZPK", tenant_role: "member", status: "active", runtime: "codex",
        username: "bytedance", machine: "host-b", project: "自进化", last_seen_at: "2026-12-16T12:05:00Z" },
      { user_id: "zpk", display_name: "ZPK", tenant_role: "member", status: "active", runtime: "workbuddy",
        username: "zpk", machine: "host-a" },
      { user_id: "zpk", display_name: "ZPK", tenant_role: "member", status: "active", runtime: "doubao-work",
        username: "zpk", machine: "host-a" },
      { user_id: "alice", display_name: "Alice", tenant_role: "member", status: "active", runtime: "claude-code",
        username: "alice", machine: "host-c", last_seen_at: "2026-12-16T11:00:00Z" },
    ],
  });
  render(<ConnectedAgents tenantId="alpha" currentUserId="zpk" />);
  expect(await screen.findByText("已接入的智能体")).toBeTruthy();
  await waitFor(() => expect(screen.getAllByText("Codex")).toHaveLength(2));
  for (const [name, asset] of [["Codex", "chatgpt.svg"], ["WorkBuddy", "workbuddy.svg"], ["豆包工作", "doubao-work.png"]]) {
    expect(screen.getAllByRole("heading", { name })[0].closest("article")?.querySelector("img")
      ?.getAttribute("src")).toContain(asset);
  }
  expect(screen.getAllByText("host-a")).toHaveLength(3);
  expect(screen.getByText("host-b")).toBeTruthy();
  expect(screen.getByText("ZPK（zpk）")).toBeTruthy();
  expect(screen.queryByText("Claude Code")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /Alice/ }));
  await waitFor(() => expect(screen.getByText("Claude Code")).toBeTruthy());
  expect(screen.getByText("host-c")).toBeTruthy();
  expect(api).toHaveBeenCalledWith("/api/agent-connections");
});

it("shows an empty state before any agent is connected", async () => {
  vi.mocked(api).mockResolvedValue({ count: 0, agents: [] });
  render(<ConnectedAgents tenantId="alpha" />);
  expect(await screen.findByText(/暂无已接入的智能体/)).toBeTruthy();
});
