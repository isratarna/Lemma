import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { NoteFeedback } from "./api-types";
import {
  checkScope,
  isInkQuote,
  feedbackCounts,
  groupFeedback,
  isFeedbackStale,
  padKey,
  pageNoteCount,
  summaryChip,
} from "./feedback";

let n = 0;
function fb(over: Partial<NoteFeedback> = {}): NoteFeedback {
  n += 1;
  return {
    id: `f${n}`,
    document_id: "d1",
    page: 1,
    side: "left",
    status: "issue",
    severity: "error",
    quote: "E[X] = 3",
    message: "Not what the slide says.",
    suggestion: null,
    slide_ids: [],
    confidence: 0.9,
    stale: false,
    dismissed: false,
    created_at: `2026-11-24T10:00:${String(n % 60).padStart(2, "0")}Z`,
    ...over,
  };
}

describe("grouping feedback by pad", () => {
  it("groups by page and side", () => {
    const g = groupFeedback([
      fb({ page: 1, side: "left" }),
      fb({ page: 1, side: "right" }),
      fb({ page: 2, side: "left" }),
      fb({ page: 1, side: "left" }),
    ]);
    expect([...g.keys()].sort()).toEqual(["1:left", "1:right", "2:left"]);
    expect(g.get(padKey(1, "left"))).toHaveLength(2);
  });

  it("orders mistakes before warnings before notes, with OK items last", () => {
    const g = groupFeedback([
      fb({ id: "ok", status: "ok", severity: "info" }),
      fb({ id: "note", status: "issue", severity: "info" }),
      fb({ id: "warn", status: "uncertain", severity: "warning" }),
      fb({ id: "err", status: "issue", severity: "error" }),
    ]);
    expect(g.get("1:left")!.map((f) => f.id)).toEqual(["err", "warn", "note", "ok"]);
  });

  it("puts fresh feedback before stale feedback of the same severity", () => {
    const g = groupFeedback([fb({ id: "old", stale: true }), fb({ id: "new" })]);
    expect(g.get("1:left")!.map((f) => f.id)).toEqual(["new", "old"]);
  });

  it("hides dismissed items unless asked", () => {
    const items = [fb({ id: "a" }), fb({ id: "b", dismissed: true })];
    expect(groupFeedback(items).get("1:left")!.map((f) => f.id)).toEqual(["a"]);
    expect(groupFeedback(items, { includeDismissed: true }).get("1:left")).toHaveLength(2);
    expect(groupFeedback([fb({ dismissed: true })]).size).toBe(0);
  });

  it("does not mutate its input", () => {
    const items = [fb({ severity: "info" }), fb({ severity: "error" })];
    const copy = [...items];
    groupFeedback(items);
    expect(items).toEqual(copy);
  });
});

describe("counts and staleness", () => {
  it("counts open mistakes, warnings, unsure and out-of-date items", () => {
    const c = feedbackCounts([
      fb({ severity: "error" }),
      fb({ severity: "error", stale: true }),
      fb({ severity: "warning" }),
      fb({ status: "uncertain", severity: "warning" }),
      fb({ status: "ok", severity: "info" }),
      fb({ dismissed: true }),
    ]);
    // The stale mistake is counted as out of date, not as a live mistake.
    expect(c).toEqual({ issues: 1, warnings: 1, uncertain: 1, ok: 1, stale: 1, open: 5, dismissed: 1 });
  });

  it("counts a page's notes without the OK items or dismissed ones", () => {
    const items = [
      fb({ page: 3 }),
      fb({ page: 3, status: "ok" }),
      fb({ page: 3, dismissed: true }),
      fb({ page: 4 }),
    ];
    expect(pageNoteCount(items, 3)).toBe(1);
    expect(pageNoteCount(items, 9)).toBe(0);
  });

  it("trusts the server's stale flag", () => {
    expect(isFeedbackStale({ stale: true, created_at: "2026-11-24T10:00:00Z" })).toBe(true);
    expect(isFeedbackStale({ stale: false, created_at: "2026-11-24T10:00:00Z" })).toBe(false);
  });

  it("marks feedback stale as soon as the pad is edited after the check", () => {
    const item = { stale: false, created_at: "2026-11-24T10:00:00Z" };
    const checked = Date.parse(item.created_at);
    expect(isFeedbackStale(item, checked + 1000)).toBe(true);
    expect(isFeedbackStale(item, checked - 1000)).toBe(false);
    expect(isFeedbackStale({ stale: false, created_at: "garbage" }, 5)).toBe(false);
  });
});

describe("course summary chip", () => {
  const base = { checked_pads: 4, issues: 0, warnings: 0, stale: 0, by_document: [] };
  it("says when nothing has been checked", () => {
    expect(summaryChip(null)).toEqual({ text: "Notes not checked yet", tone: "none" });
    expect(summaryChip({ ...base, checked_pads: 0 }).tone).toBe("none");
  });
  it("is calm when nothing was found", () => {
    expect(summaryChip(base)).toEqual({ text: "No problems found (4 notes checked)", tone: "clear" });
    expect(summaryChip({ ...base, checked_pads: 1 }).text).toBe("No problems found (1 note checked)");
  });
  it("lists what needs attention", () => {
    expect(summaryChip({ ...base, issues: 2, warnings: 3, stale: 1 })).toEqual({
      text: "2 mistakes in your notes, 3 to check, 1 out of date",
      tone: "attention",
    });
    expect(summaryChip({ ...base, issues: 1 }).text).toBe("1 mistake in your notes");
  });
});

describe("ink findings", () => {
  it("recognises the [ink] quote the checker files for handwriting", () => {
    expect(isInkQuote("[ink]")).toBe(true);
    expect(isInkQuote(" [Ink] ")).toBe(true);
    expect(isInkQuote("E[X] = 3")).toBe(false);
    expect(isInkQuote(null)).toBe(false);
  });
});

describe("check scope", () => {
  it("is one page or the whole document", () => {
    expect(checkScope(4)).toEqual({ pages: [4] });
    expect(checkScope(null)).toEqual({ pages: null });
  });
});

describe("feedback stays apart from the pads", () => {
  const read = (rel: string) => readFileSync(new URL(rel, import.meta.url), "utf8");
  const importsOf = (src: string) => [...src.matchAll(/from\s+["']([^"']+)["']/g)].map((m) => m[1]);

  it("lib/feedback.ts imports nothing from the note store or the pads", () => {
    for (const spec of importsOf(read("./feedback.ts"))) {
      expect(spec).not.toMatch(/notes|MarginPad|InkCanvas|autosave/i);
    }
  });

  it("the feedback panel never touches the note store, autosave or save calls", () => {
    const src = read("../components/reader/FeedbackPanel.tsx");
    for (const spec of importsOf(src)) {
      expect(spec).not.toMatch(/\/notes$|MarginPad|InkCanvas|autosave/i);
    }
    expect(src).not.toMatch(/saveNote|notes\.update|store\.set|NotesStore/);
  });
});
