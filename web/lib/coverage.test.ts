import { describe, expect, it } from "vitest";
import type { Coverage, Slide } from "./api";
import {
  backfilledSlideIds,
  coverageBuckets,
  coverageDecks,
  coverageHeadline,
  formatPercent,
  statusCounts,
} from "./coverage";

function slide(id: string, number: number): Slide {
  return {
    id,
    document_id: "d1",
    page: number,
    index_on_page: 0,
    bbox: [0, 0, 1, 1],
    number,
    title: `T${number}`,
    text: "x",
    ocr_used: false,
  };
}

function coverage(extra: Partial<Coverage> = {}): Coverage {
  return {
    course_id: "c1",
    generated: true,
    complete: false,
    total_slides: 6,
    slides_with_text: 5,
    cited_slides: 3,
    percent_cited: 60,
    skipped: [{ slide_id: "s2", document_id: "d1", number: 2, title: "T2", reason: "Title slide" }],
    no_text: [{ slide_id: "s5", document_id: "d1", number: 5, title: null }],
    missing: [{ slide_id: "s6", document_id: "d1", number: 6, title: "T6" }],
    invalid_citations_dropped: 0,
    ...extra,
  };
}

const deck = {
  document: { id: "d1", filename: "deck.pdf" },
  slides: [6, 5, 4, 3, 2, 1].map((n) => slide(`s${n}`, n)),
};

describe("coverageDecks", () => {
  it("assigns every slide exactly one status, in slide order", () => {
    const [d] = coverageDecks(coverage(), [deck], new Set(["s3"]));
    expect(d.cells.map((c) => [c.number, c.status])).toEqual([
      [1, "cited"],
      [2, "skipped"],
      [3, "backfilled"],
      [4, "cited"],
      [5, "no_text"],
      [6, "missing"],
    ]);
    expect(d.cells[1].reason).toBe("Title slide");
    expect(d.cells[0].href).toBe("/documents/d1?slide=1");
  });

  it("gap statuses win over backfill", () => {
    const [d] = coverageDecks(coverage(), [deck], new Set(["s6", "s2"]));
    expect(d.cells.find((c) => c.number === 6)!.status).toBe("missing");
    expect(d.cells.find((c) => c.number === 2)!.status).toBe("skipped");
  });

  it("treats every slide as missing before notes are generated", () => {
    const cov = coverage({ generated: false, skipped: [], no_text: [], missing: [], cited_slides: 0, percent_cited: 0 });
    const [d] = coverageDecks(cov, [deck]);
    expect(new Set(d.cells.map((c) => c.status))).toEqual(new Set(["missing"]));
  });

  it("counts statuses", () => {
    expect(statusCounts(coverageDecks(coverage(), [deck], new Set(["s3"])))).toEqual({
      cited: 2,
      backfilled: 1,
      skipped: 1,
      no_text: 1,
      missing: 1,
    });
  });
});

describe("headline and percent", () => {
  it("states N of M slides covered with the backend's percentage", () => {
    expect(coverageHeadline(coverage()).text).toBe("3 of 5 slides covered (60%)");
    expect(
      coverageHeadline(coverage({ cited_slides: 1, slides_with_text: 1, percent_cited: 100 })).text,
    ).toBe("1 of 1 slide covered (100%)");
  });

  it("formats percentages without overstating coverage", () => {
    expect(formatPercent(100)).toBe("100");
    expect(formatPercent(97.5)).toBe("97.5");
    expect(formatPercent(33.333)).toBe("33.3");
    expect(formatPercent(99.96)).toBe("99.9");
    expect(formatPercent(-3)).toBe("0");
    expect(formatPercent(NaN)).toBe("0");
  });

  it("splits total slides into four mutually exclusive buckets", () => {
    const buckets = coverageBuckets(coverage());
    expect(buckets.map((b) => [b.key, b.count])).toEqual([
      ["cited", 3],
      ["skipped", 1],
      ["no_text", 1],
      ["missing", 1],
    ]);
    const sum = buckets.reduce((a, b) => a + b.percent, 0);
    expect(Math.round(sum)).toBe(100);
  });

  it("collects backfilled ids across topics", () => {
    expect(backfilledSlideIds([{ backfilled_slide_ids: ["a", "b"] }, {}, { backfilled_slide_ids: ["b", "c"] }])).toEqual(
      new Set(["a", "b", "c"]),
    );
  });
});
