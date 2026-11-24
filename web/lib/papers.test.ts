import { describe, expect, it } from "vitest";
import type { Paper, Question } from "./api-types";
import {
  answerCounts,
  confidenceBand,
  confidencePercent,
  paperPatch,
  paperTitle,
  questionRows,
  verifierBadge,
} from "./papers";

const base = { verifier_enabled: true, verifier_reason: null, computed: null, corrected_answer: null, final_answer: "0.25" };

describe("verifier badge", () => {
  it("says Verified only when the verifier agreed", () => {
    const b = verifierBadge({ ...base, verdict: "agrees", computed: "0.25" });
    expect(b.kind).toBe("verified");
    expect(b.label).toBe("Verified");
    expect(b.detail).toContain("0.25");
  });

  it("shows the corrected value when it disagrees", () => {
    const b = verifierBadge({ ...base, verdict: "disagrees", computed: "0.3", corrected_answer: "0.30" });
    expect(b.kind).toBe("disagrees");
    expect(b.label).toBe("Disagrees");
    expect(b.detail).toBe("Re-computed value: 0.30 (the answer says 0.25)");
  });

  it("falls back to the computed value, then the reason", () => {
    expect(verifierBadge({ ...base, verdict: "disagrees", computed: "7" }).detail).toContain("7");
    expect(verifierBadge({ ...base, verdict: "disagrees", verifier_reason: "units differ" }).detail).toBe("units differ");
  });

  it("explains unverifiable answers", () => {
    expect(verifierBadge({ ...base, verdict: "unverifiable", verifier_reason: "no numbers" })).toMatchObject({
      kind: "unverifiable",
      detail: "no numbers",
    });
    expect(verifierBadge({ ...base, verdict: "unverifiable" }).detail).toBeTruthy();
  });

  it("never calls an unchecked answer verified", () => {
    const off = verifierBadge({ ...base, verdict: null, verifier_enabled: false });
    expect(off.kind).toBe("unchecked");
    expect(off.detail).toMatch(/switched off/);
    const none = verifierBadge({ ...base, verdict: null });
    expect(none.kind).toBe("unchecked");
    expect(none.detail).toMatch(/no short final answer/);
  });
});

describe("topic confidence", () => {
  it("bands and formats", () => {
    expect(confidenceBand(0.9)).toBe("high");
    expect(confidenceBand(0.75)).toBe("high");
    expect(confidenceBand(0.6)).toBe("medium");
    expect(confidenceBand(0.1)).toBe("low");
    expect(confidencePercent(0.826)).toBe("83%");
    expect(confidencePercent(1)).toBe("100%");
    expect(confidencePercent(7)).toBe("100%");
    expect(confidencePercent(Number.NaN)).toBe("0%");
  });
});

const paper = (over: Partial<Paper> = {}): Paper => ({
  document_id: "d",
  course_id: "c",
  filename: "final_s19.pdf",
  title: null,
  year: null,
  term: null,
  exam_type: null,
  edited: false,
  segmenter: "heuristic",
  segmented_at: null,
  question_count: 0,
  ...over,
});

describe("paper title and metadata form", () => {
  it("builds a title from the metadata, else title, else filename", () => {
    expect(paperTitle(paper({ year: 2019, term: "Spring", exam_type: "midterm" }))).toBe("2019 Spring Midterm");
    expect(paperTitle(paper({ year: 2019 }))).toBe("2019");
    expect(paperTitle(paper({ title: " Probability Final " }))).toBe("Probability Final");
    expect(paperTitle(paper())).toBe("final_s19.pdf");
  });

  it("turns the form into a PATCH body", () => {
    expect(paperPatch({ year: "2019", term: " Fall ", examType: "final" })).toEqual({
      ok: true,
      patch: { year: 2019, term: "Fall", exam_type: "final" },
    });
    expect(paperPatch({ year: "", term: "", examType: "" })).toEqual({
      ok: true,
      patch: { year: null, term: null, exam_type: null },
    });
  });

  it("rejects bad years and long terms", () => {
    expect(paperPatch({ year: "19", term: "", examType: "" }).ok).toBe(false);
    expect(paperPatch({ year: "1800", term: "", examType: "" }).ok).toBe(false);
    expect(paperPatch({ year: "2019", term: "x".repeat(33), examType: "" }).ok).toBe(false);
  });
});

const q = (id: string, order: number, parent: string | null, leaf = true, answer = false): Question =>
  ({
    id,
    order,
    parent_id: parent,
    is_leaf: leaf,
    answer: answer ? ({} as Question["answer"]) : null,
  }) as Question;

describe("question order", () => {
  it("nests parts under their stems in reading order", () => {
    const rows = questionRows([q("b", 2, "a"), q("a", 1, null, false), q("c", 3, "b"), q("d", 4, null)]);
    expect(rows.map((r) => [r.question.id, r.depth])).toEqual([
      ["a", 0],
      ["b", 1],
      ["c", 2],
      ["d", 0],
    ]);
  });

  it("shows orphans at the top level", () => {
    expect(questionRows([q("x", 1, "missing")])[0].depth).toBe(0);
  });

  it("survives a parent cycle", () => {
    const rows = questionRows([q("a", 1, "b"), q("b", 2, "a")]);
    expect(rows).toHaveLength(2);
  });

  it("counts answered leaves", () => {
    expect(answerCounts([q("a", 1, null, false), q("b", 2, "a", true, true), q("c", 3, "a", true)])).toEqual({
      leaves: 2,
      answered: 1,
    });
  });
});
