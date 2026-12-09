// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import ExperienceLibraryView from "./ExperienceLibraryView";
import { candidateExperiencePaths } from "./experiencePaths";
import { api } from "@/api/client";

afterEach(cleanup);

vi.mock("@/api/client", () => ({
  api: vi.fn(async (path: string, options?: RequestInit) => {
    const url = new URL(path, "https://te.test");
    const connection = url.searchParams.get("connection_id");
    if (url.pathname === "/api/ma/connections") {
      return { connections: ["MA-A", "MA-B"].map(connection_id => ({ connection_id, enabled: true })) };
    }
    if (url.pathname === "/api/skills") {
      return { skills: [
        { name: "video-skill", connection_id: connection, version: 8, files: [
          { path: "References/Experience/shot.md" }, { path: "References/Experience/review.md" },
          { path: "SKILL.md" }, { path: "References/Experience/script.py" },
        ] },
        { name: "no-notes", files: [{ path: "References/reference.md" }] },
      ] };
    }
    if (url.pathname === "/api/sessions/page") {
      return { sessions: [{
        session_id: "history-s1", title: "旧版镜头测试",
        business_time: "2026-11-27T11:00:00Z", ingested_at: "2026-12-02T11:00:00Z",
      }], has_more: false };
    }
    if (url.pathname === "/api/skill-evolution/experience/drafts") {
      return { drafts: [
        { draft_id: "review-one", connection_id: "MA-B", skill_name: "video-skill",
          path: "References/Experience/分段检查.md", title: "分段检查效果", markdown: "从中间帧检查叠层。",
          status: "ready_for_review", source_groups: ["g-same"], sources: [{ session_id: "s1", turn: 2 }] },
        { draft_id: "review-related", connection_id: "MA-B", skill_name: "direction-skill",
          path: "References/Experience/方向.md", title: "方向待审", markdown: "先确认镜头方向。",
          status: "ready_for_review", target_candidate_id: "direction-pending",
          source_groups: ["g-same"], sources: [{ session_id: "s1-segment2", turn: 1 }] },
        { draft_id: "review-two", connection_id: "MA-B", skill_name: "video-skill",
          path: "References/Experience/声音.md", title: "声音验收", markdown: "核对声音入点。",
          status: "ready_for_review", sources: [{ session_id: "s3", turn: 1 }] },
        { draft_id: "published-one", skill_name: "video-skill", path: "References/Experience/shot.md", title: "已发布的镜头检查",
          status: "published", sources: [] },
      ] };
    }
    if (url.pathname === "/api/skill-evolution/experience") {
      return options?.method === "POST" ? { job_id: "experience:manual" } : { jobs: [{
        command_id: "experience:manual", target_skill: "video-skill", connection_id: "MA-B",
        created_at: "2026-11-29T01:00:00Z", outcome: "waiting_for_candidate_slot",
      }] };
    }
    if (url.pathname.endsWith("/result")) return { result: { status: "waiting_for_candidate_slot", notes: [{
      path: "References/Experience/note.md", markdown: "# 分段检查效果", sources: [{ session_id: "s1", turn: 2 }],
    }] } };
    return { content: `# ${connection} ${url.searchParams.get("path")?.split("/").pop()}`, version: 8 };
  }),
}));

it("submits specific archived Sessions and offers recovery for an older retained draft", async () => {
  render(<ExperienceLibraryView active canManage />);
  fireEvent.click(screen.getByRole("button", { name: "从历史会话提炼" }));
  fireEvent.change(screen.getByRole("textbox", { name: /会话归档 ID/ }), { target: { value: "s1\ns2,s1" } });
  const option = await screen.findByRole("option", { name: "video-skill · MA-B" });
  fireEvent.change(screen.getByRole("combobox", { name: "目标 Skill" }), { target: { value: (option as HTMLOptionElement).value } });
  fireEvent.click(screen.getByRole("button", { name: "开始提炼" }));
  expect(await screen.findByText("分段检查效果", { selector: "summary" })).toBeVisible();
  expect(api).toHaveBeenCalledWith("/api/skill-evolution/experience", expect.objectContaining({
    method: "POST", body: JSON.stringify({ session_ids: ["s1", "s2"], target_skill: "video-skill", connection_id: "MA-B" }),
  }));
  fireEvent.click(screen.getByRole("button", { name: "重试送审" }));
  expect(api).toHaveBeenCalledWith("/api/skill-evolution/experience", expect.objectContaining({
    method: "POST", body: JSON.stringify({ draft_job_id: "experience:manual" }),
  }));
});

it("lists archives from the selected Skill connection and submits the selected history", async () => {
  render(<ExperienceLibraryView active canManage />);
  fireEvent.click(screen.getByRole("button", { name: "从历史会话提炼" }));
  const option = await screen.findByRole<HTMLOptionElement>("option", { name: "video-skill · MA-B" });
  fireEvent.change(screen.getByRole("combobox", { name: "目标 Skill" }), { target: { value: option.value } });
  fireEvent.click(screen.getByRole("button", { name: "浏览历史归档" }));
  fireEvent.click(await screen.findByRole("checkbox", { name: /旧版镜头测试.*发生.*入库/ }));
  expect(api).toHaveBeenCalledWith(expect.stringContaining("connection_id=MA-B&readable_only=true"), expect.anything());
  fireEvent.click(screen.getByRole("button", { name: "开始提炼" }));
  expect(api).toHaveBeenCalledWith("/api/skill-evolution/experience", expect.objectContaining({
    method: "POST", body: JSON.stringify({
      session_ids: ["history-s1"], target_skill: "video-skill", connection_id: "MA-B",
    }),
  }));
});

it("starts candidate Topic consolidation without a Session ID", async () => {
  render(<ExperienceLibraryView active canManage />);
  fireEvent.click(screen.getByRole("button", { name: "从历史会话提炼" }));
  const option = await screen.findByRole<HTMLOptionElement>("option", { name: "video-skill · MA-B" });
  fireEvent.change(screen.getByRole("combobox", { name: "目标 Skill" }), { target: { value: option.value } });
  expect(screen.getByRole("button", { name: "开始提炼" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "归并候选已有经验" }));
  expect(api).toHaveBeenCalledWith("/api/skill-evolution/experience", expect.objectContaining({
    method: "POST", body: JSON.stringify({ target_skill: "video-skill", connection_id: "MA-B", merge_topics: true }),
  }));
  expect(await screen.findByText("分段检查效果", { selector: "summary" })).toBeVisible();
});

it("opens notes from the selected Skill's own MA connection and excludes other files", async () => {
  render(<ExperienceLibraryView active />);
  expect(await screen.findByRole("heading", { name: "MA-A review.md" })).toBeVisible();
  const rows = await screen.findAllByRole("button", { name: /video-skill/ });
  expect(rows).toHaveLength(2);
  expect(screen.queryByText("no-notes")).not.toBeInTheDocument();
  fireEvent.click(rows.find(row => within(row).queryByText(/MA-B/))!);
  expect(await screen.findByRole("heading", { name: "MA-B review.md" })).toBeVisible();
  const files = within(screen.getByRole("navigation", { name: "经验文件" }));
  expect(files.queryByRole("button", { name: "script.py" })).not.toBeInTheDocument();
  expect(files.queryByRole("button", { name: "SKILL.md" })).not.toBeInTheDocument();
  fireEvent.click(files.getByRole("button", { name: "shot.md" }));
  expect(await screen.findByRole("heading", { name: "MA-B shot.md" })).toBeVisible();
});

it("shows related notes without a separate publication workflow", async () => {
  render(<ExperienceLibraryView active canManage />);
  fireEvent.click(screen.getByRole("button", { name: "待发布经验" }));
  expect((await screen.findAllByText("分段检查效果")).length).toBeGreaterThan(0);
  expect(screen.queryByText("已发布的镜头检查")).not.toBeInTheDocument();
  expect(screen.getByText("经验随 Skill 候选一起发布")).toBeInTheDocument();
  fireEvent.click(screen.getByText("方向待审"));
  expect(within(screen.getByText("方向待审").closest("details")!).getByText("先确认镜头方向。")).toBeVisible();
  fireEvent.click(screen.getByText("分段检查效果"));
  expect(within(screen.getByText("分段检查效果").closest("details")!).getByText("从中间帧检查叠层。")).toBeVisible();
  expect(screen.getByText(/同一会话的关联经验 · direction-skill · 方向待审/)).toBeVisible();
  expect(screen.queryByRole("button", { name: "审核并发布" })).not.toBeInTheDocument();
  expect(screen.queryByRole("checkbox", { name: /选择经验/ })).not.toBeInTheDocument();
  expect(api).not.toHaveBeenCalledWith("/api/skill-evolution/experience/drafts/publish", expect.anything());
});

it("shows merged topics in mixed candidates and ignores retired notes", () => {
  expect(candidateExperiencePaths({ job_id: "job", bundle_diff: { files: [
    { path: "References/Experience/unchanged.md", status: "unchanged" },
    { path: "References/Experience/deleted.md", status: "deleted" },
    { path: "references/experience/merged-topic.md", status: "added" },
    { path: "SKILL.md", status: "modified" },
  ] } })).toEqual(["references/experience/merged-topic.md"]);
});
