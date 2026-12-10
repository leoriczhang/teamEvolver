// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { maReplayModels, type MAConnection } from "@/features/ma/api/client";
import ReplayModelSelect from "./ReplayModelSelect";

vi.mock("@/features/ma/api/client", () => ({ maReplayModels: vi.fn() }));
afterEach(cleanup);

it("uses the selected connection's catalog even if the previous response arrives last", async () => {
  let finish!: (result: { models: string[] }) => void;
  vi.mocked(maReplayModels).mockImplementation(async id => id === "first"
    ? new Promise(resolve => { finish = resolve; }) : { models: ["second-model"] });
  const save = vi.fn();
  const props = (id: string) => ({ busy: false, save, connection: {
    connection_id: id, config: { replay_model_id: "" },
  } as MAConnection });
  const view = render(<ReplayModelSelect {...props("first")} />);
  view.rerender(<ReplayModelSelect {...props("second")} />);
  await screen.findByRole("option", { name: "second-model" });
  await act(async () => finish({ models: ["first-model"] }));
  expect(screen.queryByRole("option", { name: "first-model" })).toBeNull();
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "second-model" } });
  fireEvent.click(screen.getByRole("button", { name: "保存回放模型" }));
  expect(save).toHaveBeenCalledWith("second-model");
});
