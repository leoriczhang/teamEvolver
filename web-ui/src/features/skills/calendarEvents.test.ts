import { describe, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import { addDays, beijingDay, loadCalendar, monday } from "./calendarEvents";

vi.mock("@/api/client", () => ({ api: vi.fn() }));

describe("event calendar", () => {
  it("changes days and weeks at Beijing midnight, including across years", () => {
    const day = beijingDay(new Date("2026-01-04T16:00:00Z"));
    expect(day).toBe("2026-01-05");
    expect(monday(day)).toBe("2026-01-05");
    expect(addDays(monday(day), -7)).toBe("2025-12-29");
    expect(monday(beijingDay(new Date("2026-01-04T15:59:59Z")))).toBe("2025-12-29");
  });

  it("keeps dated activity if one source fails, without inferring a publication time", async () => {
    vi.mocked(api).mockImplementation(async path => {
      if (path.startsWith("/api/replays/")) throw new Error("unavailable");
      if (path.startsWith("/api/jobs/history?")) return { jobs: [{
        job_id: "experience:1", kind: "skill.experience", category: "experience", status: "succeeded", attempt: 1,
        created_at: "2026-01-04T16:30:00Z",
      }], has_more: false } as never;
      return { has_more: true, candidates: [
        { job_id: "x", skill_name: "director", created_at: "2026-01-04T15:00:00Z",
          review_status: "published", decided_at: "2026-01-04T16:00:00Z", decision: { version: 2 } },
        { job_id: "y", skill_name: "composition", created_at: "2026-01-04T17:00:00Z",
          review_status: "published", updated_at: "2026-01-04T18:00:00Z" },
      ] } as never;
    });
    const data = await loadCalendar("2026-01-05", new AbortController().signal);
    expect(api).toHaveBeenCalledWith(expect.stringContaining("start=2026-01-05&end=2026-01-11"), expect.anything());
    expect(data.unavailable).toEqual(["回放"]);
    expect(data.capped).toEqual(["候选与发布"]);
    expect(data.events.map(e => [e.kind, e.id, beijingDay(new Date(e.timestamp))])).toEqual([
      ["candidate", "x", "2026-01-04"],
      ["publication", "x", "2026-01-05"],
      ["experience", "experience:1", "2026-01-05"],
      ["candidate", "y", "2026-01-05"],
    ]);
  });
});
