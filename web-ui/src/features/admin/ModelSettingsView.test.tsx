// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "@/api/client";
import ModelSettingsView from "./ModelSettingsView";

vi.mock("@/api/client", () => ({ api: vi.fn() }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it("requires a platform on first setup and uses its URL in the model request", async () => {
  const model = { model: "fixture", base_url: "https://example.com/v1", api_key_present: false };
  vi.mocked(api).mockImplementation(async path => path === "/api/model-settings" ? model : { prompts: [] });
  render(<ModelSettingsView active user={{ id: "fixture", role: "admin" }} />);
  const select = screen.getByLabelText("分析模型平台");
  await waitFor(() => expect(select).not.toBeDisabled());
  const save = screen.getByRole("button", { name: "保存全部" });
  expect(save).toBeDisabled();
  fireEvent.change(select, { target: { value: "byteplus" } });
  fireEvent.click(save);
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/model-settings", expect.objectContaining({
    method: "PUT", body: expect.stringContaining('"base_url":"https://ark.ap-southeast.bytepluses.com/api/v3"'),
  })));
});

it("keeps the saved endpoint and requires a fresh key when changing platforms", async () => {
  const model = { model: "fixture", base_url: "https://ark.ap-southeast.bytepluses.com/api/v3", api_key_present: true };
  vi.mocked(api).mockImplementation(async path => path === "/api/model-settings" ? model : { prompts: [] });
  render(<ModelSettingsView active user={{ id: "fixture", role: "admin" }} />);
  const select = screen.getByLabelText("分析模型平台");
  await waitFor(() => expect(select).toHaveValue("byteplus"));
  const testButton = screen.getByRole("button", { name: "测试默认模型" });
  expect(testButton).toBeEnabled();
  fireEvent.change(select, { target: { value: "volcengine" } });
  expect(screen.getByDisplayValue("https://ark.cn-beijing.volces.com/api/v3")).toBeVisible();
  expect(testButton).toBeDisabled();
  fireEvent.change(screen.getByPlaceholderText("输入新值可替换现有 key"), { target: { value: "fixture-new" } });
  expect(testButton).toBeEnabled();
});
