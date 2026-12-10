import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { ReportDocument, reportHTML } from "./DailyEvolutionReportView";

it("exports the same report as a standalone HTML page with safe Ark links and recorded comparisons", () => {
  const original = "sesn-20261204045921-whjivk28tq";
  const replay = "sesn-20261205123048-nkadvy6jt5";
  const now = "2026-12-05T12:00:00Z";
  const html = reportHTML(renderToStaticMarkup(<ReportDocument report={{
    day: "2026-12-05", tenant_id: "video-studio",
    start: "2026-12-04T23:00:00+08:00", end: "2026-12-05T23:00:00+08:00",
    replay_start: "2026-12-03T23:00:00+08:00",
    events: [{ candidate_id: "test", seq: 2, revision: 2, base_version: 1,
      skill_name: "video-compose", created_at: now, kind: "candidate",
      prompt_changes: { rationale: "<script>bad()</script>", edit_summary: "", file_count: 1,
        files: [{ path: "SKILL.md", status: "modified", reason: "", excerpt: ["-旧方法", "+新方法"] }] },
      sources: [{ session_id: "formal", native_session_id: original, title: "访谈" }] }],
    brief: {
      unavailable: [], historical_incomplete: false,
      changes: [
        { event_key: "test:2", skill: "video-compose", path: "SKILL.md", action: "modified", text: "出片前增加可播放性检查。" },
        { event_key: "test:2", skill: "video-compose", path: "SKILL.md", action: "deleted", text: "取消强制转码。" },
      ],
      experiences: [{ event_key: "test:2", skill: "video-compose", path: "references/experience/样片验收.md",
        text: "有透明叠层时，先输出代表性片段，再检查边缘是否干净。" }],
    },
    replays: [{ run_id: "run", title: "RSI", verdict: "accept", created_at: now,
      members: [{ skill_name: "video-compose", revision: 2 }],
      cases: [{ case_id: "one", baseline: { source: "original_session", session_id: original, tool_call_count: 53,
        metrics_missing: { total_tokens: "original_model_usage_incomplete" } },
        candidate: { session_id: replay, total_tokens: 33, tool_call_count: 6 } }] }],
    summary: { groups: { regressed: [], unresolved: [], improved: [], retained: [{
      title: "两侧都交付成片", finding: "两侧的最终回复都有可播放视频。", case_count: 1,
      evidence: [{ run_id: "run", case_id: "one", case: "RSI", requirement: "提交视频",
        before: "提供原始视频链接", after: "提供候选视频链接" }],
    }] } },
  }} />));
  expect(html).toContain("<style>");
  expect(html).toContain("待审候选 r2");
  expect(html).toContain("已发布版本 · 0");
  expect(html).toContain("归并后候选 · 1");
  expect(html).toContain("<details><summary>展开待审候选主题清单");
  expect(html).toContain("新方法");
  expect(html).toContain("Skill 改动简报");
  expect(html).toContain("经验摘要");
  expect(html).toContain('data-action="modified">修改');
  expect(html).toContain('data-action="deleted">删除');
  expect(html).toContain("样片验收");
  expect(html).toContain("先输出代表性片段");
  expect(html).toContain('href="#daily-event-test:2"');
  expect(html).toContain(`/sessions/${original}/view`);
  expect(html).toContain(`/sessions/${replay}/view`);
  expect(html).toContain(">工具调用</th><td>53</td><td>6</td>");
  expect(html).toContain(">Token 消耗</th><td>— <small>原事件缺少完整用量</small></td><td>33</td>");
  expect(html).toContain("两侧都交付成片");
  expect(html).toContain("仅在单个用例验证");
  expect(html).toContain('href="#case-run:one"');
  expect(html).not.toContain("入库与消耗");
  expect(html).toContain("&lt;script&gt;");
  expect(html).not.toContain("<script");
});
