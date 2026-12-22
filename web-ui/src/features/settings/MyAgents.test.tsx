// @vitest-environment jsdom
import { createHash } from "node:crypto";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { api } from "@/api/client";
import MyAgents from "./MyAgents";

vi.mock("@/api/client", () => ({ api: vi.fn() }));

it("registers only the digest, shows no connected device until it registers, and revokes the key", async () => {
  let digest: string | undefined;
  vi.mocked(api).mockImplementation(async (url, options) => {
    if (url === "/api/agent-connections?mine=true") return { agents: [] };
    if (url === "/api/agent-connect") return { https_url: null };
    if (url === "/api/client-credentials" && !options) return { items: [] };
    if (url === "/api/client-credentials" && options?.method === "POST") {
      const payload = JSON.parse(String(options.body));
      expect(Object.keys(payload).sort()).toEqual(["label", "token_hash"]);
      digest = payload.token_hash;
      return { credential_id: "device-1", label: payload.label, expires_at: "2027-01-30" };
    }
    if (url === "/api/client-credentials/device-1" && options?.method === "DELETE") return { revoked: true };
    throw Error("Unexpected endpoint");
  });
  render(<MyAgents tenantId="pilot" userId="alice" />);
  const button = screen.getByRole("button", { name: "生成个人 Key" }) as HTMLButtonElement;
  await waitFor(() => expect(button.disabled).toBe(false));
  fireEvent.click(button);
  const token = ((await screen.findByLabelText("个人 Key")) as HTMLInputElement).value;
  expect(token).toMatch(/^tevc_[\w-]{43}$/);
  expect(createHash("sha256").update(token).digest("hex")).toBe(digest);
  expect(screen.getByText(/暂无已接入的智能体/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "撤销" }));
  await waitFor(() => expect(screen.queryByLabelText("个人 Key")).toBeNull());
});
