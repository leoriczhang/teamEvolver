// @vitest-environment jsdom
import { createHash } from "node:crypto";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "@/api/client";
import MyAgents from "./MyAgents";

vi.mock("@/api/client", () => ({ api: vi.fn() }));

afterEach(cleanup);

it.each(["90", "permanent"])("issues a revocable %s Key without sending the raw token", async validity => {
  let digest: string | undefined;
  vi.mocked(api).mockImplementation(async (url, options) => {
    if (url === "/api/agent-connections?mine=true") return { agents: [] };
    if (url === "/api/agent-connect") return { https_url: null };
    if (url === "/api/client-credentials" && !options) return { items: [] };
    if (url === "/api/client-credentials" && options?.method === "POST") {
      const payload = JSON.parse(String(options.body));
      expect(Object.keys(payload).sort()).toEqual(validity === "permanent"
        ? ["days", "label", "token_hash"] : ["label", "token_hash"]);
      if (validity === "permanent") expect(payload.days).toBeNull();
      digest = payload.token_hash;
      return { credential_id: "device-1", label: payload.label, expires_at: validity === "permanent" ? null : "2027-01-30" };
    }
    if (url === "/api/client-credentials/device-1" && options?.method === "DELETE") return { revoked: true };
    throw Error("Unexpected endpoint");
  });
  render(<MyAgents tenantId="pilot" userId="alice" />);
  const button = screen.getByRole("button", { name: "生成个人 Key" }) as HTMLButtonElement;
  await waitFor(() => expect(button.disabled).toBe(false));
  const expiry = screen.getByRole("combobox", { name: "有效期" }) as HTMLSelectElement;
  expect(expiry.value).toBe("90");
  if (validity === "permanent") fireEvent.change(expiry, { target: { value: validity } });
  fireEvent.click(button);
  const token = ((await screen.findByLabelText("个人 Key")) as HTMLInputElement).value;
  expect(token).toMatch(/^tevc_[\w-]{43}$/);
  expect(createHash("sha256").update(token).digest("hex")).toBe(digest);
  expect(screen.getByText(validity === "permanent" ? "我的设备 · 长期有效" : /我的设备 · 到期/)).toBeTruthy();
  expect(screen.getByText(/暂无已接入的智能体/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "撤销" }));
  await waitFor(() => expect(screen.queryByLabelText("个人 Key")).toBeNull());
});
