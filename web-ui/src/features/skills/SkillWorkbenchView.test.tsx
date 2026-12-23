// @vitest-environment jsdom
import { api, tenantHeaders } from "@/api/client";
import { useConsoleLocation } from "@/consoleNavigation";
import SkillWorkbenchView from "@/features/skills/SkillWorkbenchView";
import SkillsView from "@/features/skills/SkillsView";
import "@testing-library/jest-dom/vitest";
import { act,cleanup,fireEvent,render,screen,waitFor,within } from "@testing-library/react";
import { afterEach,beforeEach,describe,expect,it,vi } from "vitest";

vi.mock("@/api/client", async importOriginal => ({
  ...await importOriginal<typeof import("@/api/client")>(), api: vi.fn(),
}));
vi.mock("@/lib/toast", () => ({ toastErr: vi.fn(), toastOk: vi.fn() }));
vi.mock("@/features/skills/workbench/CodeEditor", () => ({
  languageName: () => "Markdown",
  default: ({ path, value, onChange }: { path: string; value: string; onChange: (value: string) => void }) => <textarea aria-label={`代码编辑器 ${path}`} value={value} onChange={(event) => onChange(event.target.value)} />,
}));
const mockApi = vi.mocked(api);
const md = "---\nname: demo\ndescription: Example\n---\nOriginal";
const index = { root: "/skills", name: "skills", skills: [{ name: "demo", relative_path: "demo", files: ["SKILL.md", "scripts/run.py"] }] };
const user = { id: "alice", display_name: "Alice", role: "admin" as const };
let runBody: any;

async function mockRequest(path: string, init?: RequestInit): Promise<any> {
  if (path === "/api/ma/connections") return { connections: [] };
  if (path === "/api/replay-lab/workspace") return index;
  if (path.startsWith("/api/replay-lab/workspace/demo/file")) {
    const file = new URL(path, "http://test").searchParams.get("path");
    return { path: file, editable: true, content: file === "SKILL.md" ? md : "print('old')", sha256: "original-hash" };
  }
  if (path === "/api/replay-lab/skills") return { skills: index.skills };
  if (path === "/api/replay-lab/skills/demo") return { name: "demo", skill_md: md };
  if (path.startsWith("/api/replay-lab/datasets?")) return { datasets: [{
    schema_version: "team-replay.dataset",
    dataset_id: "ds-1",
    name: "测试数据集",
    description: "",
    skills: [{ skill_id: "demo" }],
    source: { kind: "manual" },
    cases: [{
      case_id: "case-1",
      query: "Run the skill",
      skill_ids: ["demo"],
      checks: [{ id: "R01", kind: "output", text: "Complete" }],
      materials: [],
      provenance: {},
      replay: { progressive_disclosure: { batch_size: 4 } },
      metadata: {},
    }],
    metadata: {},
  }] };
  if (path.startsWith("/api/replay-lab/runs?")) return { runs: [] };
  if (path === "/api/replay-lab/runs" && init?.method === "POST") {
    runBody = JSON.parse(String(init.body));
    return { run_id: "r1", dataset_id: "ds-1", skill_name: "demo", status: "running" };
  }
  throw new Error(`Unexpected request: ${path}`);
}

async function openSkill() {
  fireEvent.click(await screen.findByRole("button", { name: "打开第一个 SKILL.md" }));
  await screen.findByRole("textbox", { name: "代码编辑器 SKILL.md" });
  await screen.findByRole("option", { name: /测试数据集/ });
}

function SkillsConsole() {
  const [{ skillTab, skillSelection }, navigate] = useConsoleLocation();
  return <SkillsView tab={skillTab ?? "versions"} selection={skillSelection} user={user} navigate={navigate} />;
}

beforeEach(() => { mockApi.mockReset(); mockApi.mockImplementation(mockRequest); runBody = undefined; window.localStorage?.clear(); window.history.replaceState(null, "", "/"); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("Skill code workbench", () => {
  it("opens SKILL.md for the exact skill from a reference URL", async () => {
    window.history.replaceState(null, "", "/?view=workspace&skill_ref=demo");
    render(<SkillsConsole />);
    expect(await screen.findByRole("textbox", { name: "代码编辑器 SKILL.md" })).toHaveValue(md);
  });

  it("opens an experiment on the selected MA connection and keeps its draft when returning to Versions", async () => {
    mockApi.mockImplementation(async (path, init) => {
      const connection = tenantHeaders(path, init?.headers).get("X-MA-Connection-Id");
      if (path === "/api/ma/connections") return { connections: [{ connection_id: "video" }, { connection_id: "visual" }] };
      const visual = { ...index.skills[0], version: 54, connection_id: "visual" };
      if (path === "/api/skills") return { skills: [visual, { ...visual, version: 53, connection_id: "video" }] };
      if (path === "/api/skills/demo/versions/54") {
        expect(connection).toBe("visual");
        return { version: 54, current_version: 54 };
      }
      if (path === "/api/replay-lab/workspace") {
        return { ...index, skills: [{ ...visual, version: connection === "visual" ? 54 : 53, connection_id: connection }] };
      }
      if (path.startsWith("/api/replay-lab/workspace/demo/file")) {
        expect(connection).toBe("visual");
        return { path: "SKILL.md", editable: true, version: 54, sha256: "original-hash", content: md + "\nVisual template" };
      }
      if (path === "/api/replay-lab/skills/demo") return { name: "demo", skill_md: md, version: 54 };
      if (path === "/api/replay-lab/runs" && init?.method === "POST") expect(connection).toBe("visual");
      return mockRequest(path, init);
    });
    render(<SkillsConsole />);
    expect(screen.getByRole("tab", { name: "版本" })).toHaveAttribute("aria-selected", "true");
    const visualRow = await screen.findByRole("row", { name: /demo visual.*v54/ });
    fireEvent.click(within(visualRow).getByRole("button", { name: "版本 / 回滚" }));
    fireEvent.click(await screen.findByRole("button", { name: "基于线上 v54 开实验" }));
    const editor = await screen.findByRole("textbox", { name: "代码编辑器 SKILL.md" });
    expect(editor).toHaveValue(md + "\nVisual template");
    fireEvent.change(editor, { target: { value: md + "\nDraft for visual" } });
    fireEvent.mouseDown(screen.getByRole("tab", { name: "版本" }), { button: 0 });
    expect(await screen.findByRole("row", { name: /demo visual.*v54/ })).toBeVisible();
    expect(screen.queryByRole("textbox", { name: "代码编辑器 SKILL.md" })).not.toBeInTheDocument();
    fireEvent.mouseDown(screen.getByRole("tab", { name: "实验" }), { button: 0 });
    expect(screen.getByRole("textbox", { name: "代码编辑器 SKILL.md" })).toHaveValue(md + "\nDraft for visual");
    await screen.findByRole("option", { name: /测试数据集/ });
    fireEvent.click(screen.getByRole("button", { name: /运行调试/ }));
    await waitFor(() => expect(runBody).toMatchObject({ skill_id: "demo", expected_version: 54, candidate_skill_md: md + "\nDraft for visual" }));
  });

  it("refuses to open a differently versioned file even if the index still shows the expected version", async () => {
    mockApi.mockImplementation(async (path, init) => {
      if (path === "/api/replay-lab/workspace") return { ...index, skills: [{ ...index.skills[0], version: 54 }] };
      if (path.startsWith("/api/replay-lab/workspace/demo/file")) {
        return { path: "SKILL.md", editable: true, version: 55, sha256: "new-hash", content: "Published just now" };
      }
      return mockRequest(path, init);
    });
    render(<SkillWorkbenchView active user={user} selection={{ name: "demo", version: 54, connectionId: "" }} />);
    expect(await screen.findByText(/当前线上版本已不是 v54/)).toBeVisible();
    expect(screen.queryByRole("textbox", { name: "代码编辑器 SKILL.md" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /运行调试/ })).not.toBeInTheDocument();
  });

  it("reads the selected cloud connection and refreshes same-name files when switching", async () => {
    mockApi.mockImplementation(async (path, init) => {
      if (path === "/api/ma/connections") return { connections: [
        { connection_id: "video", config: { display_name: "视频制作" } },
        { connection_id: "visual", config: { display_name: "视觉制作" } },
      ] };
      const connection = new Headers(init?.headers).get("X-MA-Connection-Id");
      if (path === "/api/replay-lab/workspace") return {
        ...index, skills: [{ ...index.skills[0], version: connection === "visual" ? 54 : 53 }],
      };
      if (path.startsWith("/api/replay-lab/workspace/demo/file")) return {
        path: "SKILL.md", editable: true, version: connection === "visual" ? 54 : 53,
        content: connection === "visual" ? md + "\nVisual content" : md + "\nVideo content",
      };
      return mockRequest(path, init);
    });
    render(<SkillWorkbenchView active user={user} />);
    await openSkill();
    expect(screen.getByRole("textbox", { name: "代码编辑器 SKILL.md" })).toHaveValue(md + "\nVideo content");
    expect(screen.getByText("编辑基线 v53")).toBeVisible();
    const select = screen.getByRole("combobox", { name: "工作台 MA Skill 连接" });
    expect(select).toHaveValue("video");
    fireEvent.change(select, { target: { value: "visual" } });
    await openSkill();
    expect(screen.getByRole("textbox", { name: "代码编辑器 SKILL.md" })).toHaveValue(md + "\nVisual content");
    expect(screen.getByText("编辑基线 v54")).toBeVisible();
    expect(new URLSearchParams(window.location.search).get("connection_id")).toBe("visual");
  });

  it("keeps a dirty file and connection when the user cancels switching", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    mockApi.mockImplementation((path, init) => path === "/api/ma/connections"
      ? Promise.resolve({ connections: [{ connection_id: "video" }, { connection_id: "visual" }] })
      : mockRequest(path, init));
    render(<SkillWorkbenchView active user={user} />);
    await openSkill();
    fireEvent.change(screen.getByRole("textbox", { name: "代码编辑器 SKILL.md" }), { target: { value: "Unsaved" } });
    fireEvent.change(screen.getByRole("combobox", { name: "工作台 MA Skill 连接" }), { target: { value: "visual" } });
    expect(screen.getByRole("textbox", { name: "代码编辑器 SKILL.md" })).toHaveValue("Unsaved");
    expect(screen.getByRole("combobox", { name: "工作台 MA Skill 连接" })).toHaveValue("video");
    expect(new URLSearchParams(window.location.search).get("connection_id")).toBe("video");
  });

  it("offers ZIP and Git import when the real code folder is empty", async () => {
    mockApi.mockImplementation((path, init) => path === "/api/replay-lab/workspace"
      ? Promise.resolve({ ...index, skills: [] }) : mockRequest(path, init));
    render(<SkillWorkbenchView active user={user} />);
    fireEvent.click(await screen.findByRole("button", { name: "导入 Skill 代码" }));
    expect(await screen.findByRole("dialog")).toBeVisible();
    expect(screen.getByRole("option", { name: "Git 仓库同步" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "ZIP 包上传" })).toBeInTheDocument();
    expect(screen.queryByText("Skill Lab")).not.toBeInTheDocument();
    expect(screen.queryByText("Memory Lab")).not.toBeInTheDocument();
    expect(screen.queryByText("团队与个人资产")).not.toBeInTheDocument();
  });

  it("keeps per-file edits and runs the full unsaved Candidate", async () => {
    render(<SkillWorkbenchView active user={user} />);
    await openSkill();
    fireEvent.change(screen.getByRole("textbox", { name: "代码编辑器 SKILL.md" }), { target: { value: md + "\nCandidate" } });
    fireEvent.click(screen.getByRole("button", { name: "scripts" }));
    fireEvent.click(screen.getByRole("button", { name: "run.py" }));
    fireEvent.change(await screen.findByRole("textbox", { name: "代码编辑器 scripts/run.py" }), { target: { value: "print('candidate')" } });
    fireEvent.click(screen.getByRole("tab", { name: "SKILL.md" }));
    expect(screen.getByRole("textbox", { name: "代码编辑器 SKILL.md" })).toHaveValue(md + "\nCandidate");
    fireEvent.click(screen.getByRole("button", { name: "运行 True Replay" }));
    await waitFor(() => expect(runBody).toMatchObject({ skill_id: "demo", dataset_id: "ds-1", candidate_skill_md: md + "\nCandidate", candidate_files: { "scripts/run.py": "print('candidate')" } }));
    expect(screen.getByRole("region", { name: "调试控制台" })).toBeVisible();
    expect(mockApi.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false);
  });

  it("preserves typing made while a save is in flight", async () => {
    let resolveSave!: (value: unknown) => void;
    mockApi.mockImplementation((path, init) => init?.method === "PUT" ? new Promise((resolve) => { resolveSave = resolve; }) : mockRequest(path, init));
    render(<SkillWorkbenchView active user={user} />);
    await openSkill();
    const editor = screen.getByRole("textbox", { name: "代码编辑器 SKILL.md" });
    fireEvent.change(editor, { target: { value: md + "\nSaved" } });
    fireEvent.keyDown(window, { key: "s", ctrlKey: true });
    await waitFor(() => expect(resolveSave).toBeTypeOf("function"));
    fireEvent.change(editor, { target: { value: md + "\nTyped during save" } });
    await act(async () => resolveSave({ content: md + "\nSaved", sha256: "saved-hash", editable: true }));
    expect(editor).toHaveValue(md + "\nTyped during save");
    expect(screen.getByText("1 个文件未保存")).toBeVisible();
    const saveCall = mockApi.mock.calls.find(([, init]) => init?.method === "PUT");
    expect(JSON.parse(String(saveCall?.[1]?.body))).toMatchObject({ expected_sha256: "original-hash", content: md + "\nSaved" });
  });

  it("does not discard a dirty file when closing is cancelled", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<SkillWorkbenchView active user={user} />);
    await openSkill();
    fireEvent.change(screen.getByRole("textbox", { name: "代码编辑器 SKILL.md" }), { target: { value: "Unsaved" } });
    fireEvent.click(screen.getByRole("button", { name: "关闭 demo/SKILL.md" }));
    expect(screen.getByRole("textbox", { name: "代码编辑器 SKILL.md" })).toHaveValue("Unsaved");
  });

  it("adds a nested file to the Candidate without writing to the library", async () => {
    render(<SkillWorkbenchView active user={user} />);
    await openSkill();
    fireEvent.click(screen.getByRole("button", { name: "新建文件" }));
    fireEvent.change(screen.getByRole("textbox", { name: "新文件相对路径" }), { target: { value: "references/check.md" } });
    fireEvent.click(screen.getByRole("button", { name: "创建文件" }));
    fireEvent.change(await screen.findByRole("textbox", { name: "代码编辑器 references/check.md" }), { target: { value: "New reference" } });
    fireEvent.click(screen.getByRole("button", { name: "运行 True Replay" }));
    await waitFor(() => expect(runBody?.candidate_files).toEqual({ "references/check.md": "New reference" }));
    expect(runBody.candidate_skill_md).toBe(md);
  });

  it("opens files through Ctrl+P without an OpenViking connection", async () => {
    render(<SkillWorkbenchView active user={user} />);
    await screen.findByRole("button", { name: "打开第一个 SKILL.md" });
    fireEvent.keyDown(window, { key: "p", ctrlKey: true });
    const search = screen.getByRole("textbox", { name: "快速打开文件搜索" });
    fireEvent.change(search, { target: { value: "run.py" } });
    fireEvent.keyDown(search, { key: "Enter" });
    expect(await screen.findByRole("textbox", { name: "代码编辑器 scripts/run.py" })).toHaveValue("print('old')");
    expect(mockApi.mock.calls.some(([path]) => path.includes("openviking"))).toBe(false);
  });
});
