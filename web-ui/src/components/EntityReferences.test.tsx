// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { setTenantHeaderAllowed } from "@/api/client";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { clearEntityReference, EntityReferences, readEntityReference } from "./EntityReferences";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  setTenantHeaderAllowed(false);
  window.history.replaceState(null, "", "/");
});

it("previews a Skill in place using the selected tenant and source connection", async () => {
  window.history.replaceState(null, "", "/?tenant=team-a&connection_id=current");
  setTenantHeaderAllowed(true);
  const fetchMock = vi.fn().mockResolvedValue(Response.json({ name: "视频剪辑", version: 8, skill_md: "# 剪辑说明" }));
  vi.stubGlobal("fetch", fetchMock);
  const openRow = vi.fn();
  render(<div onClick={openRow}>
    <EntityReferences text="引用 <skill>视频剪辑</skill>。" connectionId="candidate-ma" />
  </div>);
  expect(fetchMock).not.toHaveBeenCalled();
  const skill = screen.getByRole("button", { name: "Skill：视频剪辑" });
  fireEvent.click(skill);
  const preview = await screen.findByRole("dialog", { name: "视频剪辑" });
  expect(await within(preview).findByText("# 剪辑说明")).toBeVisible();
  expect(within(preview).queryByRole("link", { name: "在 MA 打开 Skill" })).not.toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledWith(`/api/skills/${encodeURIComponent("视频剪辑")}`, expect.anything());
  const headers = fetchMock.mock.calls[0][1].headers as Headers;
  expect(headers.get("X-Tenant-Id")).toBe("team-a");
  expect(headers.get("X-MA-Connection-Id")).toBe("candidate-ma");
  expect(window.location.search).toBe("?tenant=team-a&connection_id=current");

  fireEvent.keyDown(preview, { key: "Escape" });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  await waitFor(() => expect(skill).toHaveFocus());
  expect(openRow).not.toHaveBeenCalled();
});

it("shows the native cloud Skill ID and links to its resource in Ark", async () => {
  const id = "skill-20261126114150-azc9qo30g9";
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
    name: "a2v-code-clips", skill_backend: "managed-agents", skill_id: id, version: 1,
  })));
  render(<EntityReferences text="<skill>a2v-code-clips</skill>" connectionId="anything2video-ecommerce" />);
  fireEvent.click(screen.getByRole("button", { name: "Skill：a2v-code-clips" }));
  const preview = await screen.findByRole("dialog", { name: "a2v-code-clips" });
  expect(within(preview).getByText(id)).toBeVisible();
  const link = within(preview).getByRole("link", { name: "在 MA 打开 Skill" });
  expect(link).toHaveAttribute("href",
    `https://console.volcengine.com/ark/region:cn-beijing/managed-agents/skills/${id}`);
  expect(link).toHaveAttribute("target", "_blank");
});

it.each([
  ["session", "sesn:123", "会话：sesn:123", "/api/sessions/sesn%3A123", { meta: { title: "归档标题" } }, "归档标题"],
  ["candidate", "cand-3", "候选版本：cand-3", "/api/skill-candidates/cand-3/detail?include_replay=false",
    { candidate_skill_name: "剪辑候选" }, "剪辑候选"],
  ["dataset", "set-4", "数据集：set-4", "/api/datasets/set-4?limit=1", { name: "素材集" }, "素材集"],
  ["case", "set-4/case:5", "回放用例：case:5", "/api/datasets/set-4/cases/case%3A5?view=summary",
    { metadata: { title: "回放输入 A" }, query: "检查视频" }, "回放输入 A"],
])("loads the exact detail for <%s>", async (tag, value, button, path, payload, title) => {
  const fetchMock = vi.fn().mockResolvedValue(Response.json(payload));
  vi.stubGlobal("fetch", fetchMock);
  render(<EntityReferences text={`<${tag}>${value}</${tag}>`} connectionId="source-ma" />);
  fireEvent.click(screen.getByRole("button", { name: button }));
  expect(await screen.findByRole("dialog", { name: title })).toBeVisible();
  expect(fetchMock).toHaveBeenCalledWith(path, expect.anything());
  expect(fetchMock.mock.calls[0][1].headers.get("X-MA-Connection-Id")).toBe(tag === "session" ? null : "source-ma");
});

it("opens inside another dialog and keeps that dialog open when the preview closes", async () => {
  const fetchMock = vi.fn().mockResolvedValue(Response.json({ name: "数据集 A" }));
  vi.stubGlobal("fetch", fetchMock);
  const closeParent = vi.fn();
  render(<Dialog open onOpenChange={closeParent}>
    <DialogContent>
      <DialogTitle>原有详情</DialogTitle>
      <DialogDescription>保留原有详情</DialogDescription>
      <EntityReferences text="<dataset>set-a</dataset>" />
    </DialogContent>
  </Dialog>);
  fireEvent.click(screen.getByRole("button", { name: "数据集：set-a" }));
  const preview = await screen.findByRole("dialog", { name: "数据集 A" });
  fireEvent.click(within(preview).getByRole("button", { name: "关闭" }));
  expect(screen.getByRole("dialog", { name: "原有详情" })).toBeVisible();
  expect(closeParent).not.toHaveBeenCalled();
});

const sourceSessionId = "sesn-20261126031232-wawcjh7oro";
const archiveSessionId = "session_ma_ea54cfa389b689ede589bd54478feda8";
const sourceSessionUrl = `https://console.volcengine.com/ark/region:cn-beijing/managed-agents/sessions/${sourceSessionId}/view`;

it("links to the original MA session immediately for native and legacy self references", () => {
  const fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  const openRow = vi.fn();
  render(<div onClick={openRow}>
    <EntityReferences text={`<session>${archiveSessionId}</session> <session>${sourceSessionId}</session>`}
      maSession={{ archiveId: archiveSessionId, sourceId: sourceSessionId }} />
  </div>);
  const links = screen.getAllByRole("link", { name: `在 MA 打开会话：${sourceSessionId}` });
  expect(links).toHaveLength(2);
  for (const link of links) {
    expect(link).toHaveAttribute("href", sourceSessionUrl);
    expect(link).toHaveAttribute("target", "_blank");
  }
  links[0].addEventListener("click", event => event.preventDefault());
  fireEvent.click(links[0]);
  expect(openRow).not.toHaveBeenCalled();
  expect(screen.queryByText(archiveSessionId)).not.toBeInTheDocument();
  expect(fetchMock).not.toHaveBeenCalled();
});

it("resolves a different legacy archive ID through the tenant-scoped session endpoint", async () => {
  const fetchMock = vi.fn().mockResolvedValue(Response.json({ meta: { ma_parent_session_id: sourceSessionId } }));
  vi.stubGlobal("fetch", fetchMock);
  render(<EntityReferences text={`<session>${archiveSessionId}</session>`}
    maSession={{ archiveId: "session_ma_other", sourceId: "sesn-20261126031233-other" }} />);
  expect(await screen.findByRole("link", { name: `在 MA 打开会话：${sourceSessionId}` }))
    .toHaveAttribute("href", sourceSessionUrl);
  expect(fetchMock).toHaveBeenCalledWith(`/api/sessions/${archiveSessionId}`, expect.anything());
});

it("shows a useful failure and can retry without navigating", async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(Response.json({ detail: "Case not found" }, { status: 404 }))
    .mockResolvedValueOnce(Response.json({ metadata: { title: "已恢复" } }));
  vi.stubGlobal("fetch", fetchMock);
  render(<EntityReferences text="<case>set-1/case-2</case>" />);
  fireEvent.click(screen.getByRole("button", { name: "回放用例：case-2" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("找不到");
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  expect(await screen.findByRole("dialog", { name: "已恢复" })).toBeVisible();
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

it("still reads and clears earlier shared links", () => {
  window.history.replaceState(null, "", "/?view=workspace&skill_ref=demo");
  expect(readEntityReference("skill")).toBe("demo");
  clearEntityReference("skill");
  expect(window.location.search).toBe("?view=workspace");
  window.history.replaceState(null, "", "/?view=dashboard&session_ref=sesn%3A123");
  expect(readEntityReference("session")).toBe("sesn:123");
});

it("leaves unknown tags, raw HTML and invalid references as text", () => {
  const text = "<img src=x> <session>../other</session> <skill>unfinished <project>x</project>"
    + " <case>case-only</case> <case>set/../case</case> <candidate>id</dataset>";
  const { container } = render(<EntityReferences text={text} />);
  expect(container.textContent).toBe(text);
  expect(container.querySelector("a, button, img")).toBeNull();
});
