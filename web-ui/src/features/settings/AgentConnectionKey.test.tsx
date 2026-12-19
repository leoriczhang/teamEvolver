// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "@/api/client";
import AgentConnectionKey from "./AgentConnectionKey";

vi.mock("@/api/client", () => ({ api: vi.fn() }));
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

it("shows plaintext connection fields and copies each field for the setup wizard", async () => {
  vi.stubGlobal("location", new URL("https://te.example/settings"));
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  vi.mocked(api).mockResolvedValueOnce({ https_url: "https://te.example", certificate_sha256: "a".repeat(64) })
    .mockResolvedValueOnce({ tenant_id: "alpha", agent_token: "tevt_example", available: true });
  render(<AgentConnectionKey tenantId="alpha" />);
  fireEvent.click(screen.getByRole("button", { name: "查看 Agent 接入信息" }));
  await screen.findByText("tevt_example");
  expect(screen.getByText("https://te.example/")).toBeTruthy();
  expect(screen.getByText("alpha")).toBeTruthy();
  expect(screen.getByText("a".repeat(64))).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "复制租户 Key" }));
  expect(writeText).toHaveBeenLastCalledWith("tevt_example");
  await screen.findByText(/已复制租户 Key/);
  fireEvent.click(screen.getByRole("button", { name: "复制全部接入信息" }));
  expect(writeText).toHaveBeenLastCalledWith([
    "TE_URL=https://te.example/",
    "TE_TENANT=alpha",
    "TE_KEY=tevt_example",
    `TE_FINGERPRINT=${"a".repeat(64)}`,
  ].join("\n"));
  expect(api).toHaveBeenCalledWith("/api/tenants/alpha/token", { cache: "no-store" });
});

it("does not read the tenant key over HTTP", async () => {
  vi.stubGlobal("location", new URL("http://te.example/settings"));
  vi.mocked(api).mockResolvedValue({ https_url: "https://te.example" });
  render(<AgentConnectionKey tenantId="alpha" />);
  fireEvent.click(screen.getByRole("button", { name: "查看 Agent 接入信息" }));
  expect((await screen.findByRole("link", { name: "打开 HTTPS 控制台" })).getAttribute("href"))
    .toBe("https://te.example/?tenant=alpha");
  expect(api).toHaveBeenCalledExactlyOnceWith("/api/agent-connect");
});

it("shows plaintext fields over internal HTTP and falls back when Clipboard API is unavailable", async () => {
  vi.stubGlobal("location", new URL("http://10.0.0.1:52010/settings"));
  vi.stubGlobal("navigator", {});
  const execCommand = vi.fn().mockReturnValue(true);
  Object.defineProperty(document, "execCommand", { value: execCommand, configurable: true });
  vi.mocked(api).mockResolvedValueOnce({ https_url: null })
    .mockResolvedValueOnce({ tenant_id: "alpha", agent_token: "tevt_example", available: true });
  render(<AgentConnectionKey tenantId="alpha" />);
  fireEvent.click(screen.getByRole("button", { name: "查看 Agent 接入信息" }));
  await screen.findByText("tevt_example");
  expect(screen.getByText("http://10.0.0.1:52010/")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "复制租户 Key" }));
  expect(execCommand).toHaveBeenCalledWith("copy");
  await screen.findByText(/已复制租户 Key/);
});
