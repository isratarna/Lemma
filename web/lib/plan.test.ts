import { describe, expect, it } from "vitest";
import type { Topic } from "./api";
import type { TriageEntry } from "./api-types";
import { buildSlideIndex, type Deck } from "./citations";
import {
  blockMastery,
  buildTopicNotesLinks,
  dayLabel,
  daysBetween,
  formatMinutes,
  gainLabel,
  pointsPerHour,
  intervalLabel,
  masteryBand,
  masteryByPriority,
  scoreChange,
  splitTriage,
  triageBudgetLabel,
  uncoveredNames,
  validateExamForm,
} from "./plan";

describe("plan formatting", () => {
  it("formats minutes", () => {
    expect(formatMinutes(0)).toBe("0 min");
    expect(formatMinutes(45)).toBe("45 min");
    expect(formatMinutes(60)).toBe("1 h");
    expect(formatMinutes(90)).toBe("1 h 30 min");
    expect(formatMinutes(125.4)).toBe("2 h 5 min");
    expect(formatMinutes(-5)).toBe("0 min");
  });

  it("labels card intervals for the grade buttons", () => {
    expect(intervalLabel(30)).toBe("<1 min");
    expect(intervalLabel(600)).toBe("10 min");
    expect(intervalLabel(3 * 3600)).toBe("3 h");
    expect(intervalLabel(3 * 86400)).toBe("3 d");
    expect(intervalLabel(75 * 86400)).toBe("3 mo");
    expect(intervalLabel(0)).toBe("now");
  });

  it("labels days relative to today without timezone drift", () => {
    expect(daysBetween("2026-11-24", "2026-12-01")).toBe(7);
    expect(dayLabel("2026-11-24", "2026-11-24")).toBe("Today");
    expect(dayLabel("2026-11-25", "2026-11-24")).toBe("Tomorrow");
    expect(dayLabel("2026-11-27", "2026-11-24")).toBe("Fri 27 Nov");
    expect(dayLabel("nonsense", "2026-11-24")).toBe("nonsense");
  });

  it("describes the expected score before and after", () => {
    expect(scoreChange(0.42, 0.61)).toEqual({ before: "42%", after: "61%", gain: "+19 points" });
    expect(scoreChange(0.5, 0.5).gain).toBe("no change");
    expect(scoreChange(0.5, 0.49).gain).toBe("−1 point");
    expect(blockMastery(0.3, 0.6)).toBe("30% → 60%");
    expect(blockMastery(null, null)).toBeNull();
  });

  it("names the topics the plan could not cover", () => {
    const inputs = [
      { topic_id: "a", name: "Bayes", exam_weight: 0.2, mastery: 0.1, hours_to_learn: 1, slide_count: 3 },
      { topic_id: "b", name: "Variance", exam_weight: 0.2, mastery: 0.1, hours_to_learn: 1, slide_count: 3 },
    ];
    expect(uncoveredNames({ topics_not_covered: ["b", "zzz"] }, inputs)).toEqual(["Variance", "Unnamed topic"]);
  });
});

const entry = (rank: number, above: boolean): TriageEntry => ({
  rank,
  item_id: `i${rank}`,
  kind: "topic",
  topic_id: `t${rank}`,
  label: `Topic ${rank}`,
  exam_weight: 0.2,
  mastery: 0.3,
  minutes_needed: 60,
  minutes_allocated: 60,
  expected_gain: 0.1,
  marks_per_hour: 5,
  mastery_after: 0.8,
  cumulative_minutes: rank * 60,
  above_cutoff: above,
  partial: false,
  reason: "",
});

describe("triage cut-off", () => {
  it("splits at the cut-off rank", () => {
    const { above, below } = splitTriage({
      cutoff_rank: 2,
      entries: [entry(3, false), entry(1, true), entry(2, true), entry(4, false)],
    });
    expect(above.map((e) => e.rank)).toEqual([1, 2]);
    expect(below.map((e) => e.rank)).toEqual([3, 4]);
  });

  it("puts everything below the line when nothing fits", () => {
    const { above, below } = splitTriage({ cutoff_rank: 0, entries: [entry(1, false), entry(2, false)] });
    expect(above).toEqual([]);
    expect(below).toHaveLength(2);
  });

  it("never lets a flagged-out entry sit above the line", () => {
    const { above } = splitTriage({ cutoff_rank: 3, entries: [entry(1, true), entry(2, false), entry(3, true)] });
    expect(above.map((e) => e.rank)).toEqual([1, 3]);
  });

  it("states the budget", () => {
    expect(triageBudgetLabel({ days: 3, hours: 10, budget_minutes: 600 })).toBe("3 days, 10 hours");
    expect(triageBudgetLabel({ days: 1, hours: 1, budget_minutes: 60 })).toBe("1 day, 1 hour");
    expect(triageBudgetLabel({ days: null, hours: 0, budget_minutes: 90 })).toBe("1.5 hours");
  });
});

describe("mastery", () => {
  it("bands P(known)", () => {
    expect(masteryBand(0.9)).toBe("strong");
    expect(masteryBand(0.8)).toBe("strong");
    expect(masteryBand(0.6)).toBe("building");
    expect(masteryBand(0.2)).toBe("weak");
  });

  it("ranks topics by marks still at stake", () => {
    const base = { mastered: false, attempts: 0, mean_credit: null, last_practised_at: null, slide_count: 1, hours_to_learn: 1, due_cards: 0 };
    const sorted = masteryByPriority({
      topics: [
        { ...base, topic_id: "a", name: "A", order: 0, p_known: 0.9, exam_weight: 0.5 }, // 0.05
        { ...base, topic_id: "b", name: "B", order: 1, p_known: 0.2, exam_weight: 0.1 }, // 0.08
        { ...base, topic_id: "c", name: "C", order: 2, p_known: 0.2, exam_weight: 0.4 }, // 0.32
      ],
    });
    expect(sorted.map((t) => t.topic_id)).toEqual(["c", "b", "a"]);
  });
});

describe("exam settings form", () => {
  const today = "2026-11-24";

  it("accepts a valid form", () => {
    const r = validateExamForm({ date: "2026-12-10", hours: "3,5", timezone: "Asia/Dhaka" }, today);
    expect(r).toEqual({
      ok: true,
      input: { exam_date: "2026-12-10", hours_per_day: 3.5, timezone: "Asia/Dhaka" },
    });
  });

  it("allows no date yet", () => {
    const r = validateExamForm({ date: "", hours: "2", timezone: "UTC" }, today);
    expect(r.ok && r.input.exam_date).toBeNull();
  });

  it("reports each problem against its field", () => {
    const r = validateExamForm({ date: "2026-11-01", hours: "30", timezone: "Mars/Olympus" }, today);
    expect(r.ok).toBe(false);
    if (!r.ok) {
      expect(r.errors.date).toMatch(/passed/);
      expect(r.errors.hours).toMatch(/0 and 24/);
      expect(r.errors.timezone).toMatch(/timezone/);
    }
  });

  it("rejects malformed dates and blank hours", () => {
    const r = validateExamForm({ date: "10/12/2026", hours: "", timezone: "UTC" }, today);
    expect(r.ok).toBe(false);
    if (!r.ok) {
      expect(r.errors.date).toMatch(/YYYY-MM-DD/);
      expect(r.errors.hours).toBeDefined();
    }
  });

  it("allows today as the exam date", () => {
    expect(validateExamForm({ date: today, hours: "0", timezone: "UTC" }, today).ok).toBe(true);
  });
});

describe("gain label", () => {
  it("shows the block's share of the exam in points", () => {
    expect(gainLabel(0.032)).toBe("+3.2 points");
    expect(gainLabel(0.15)).toBe("+15 points");
    expect(gainLabel(0.01)).toBe("+1 point");
  });
  it("says nothing for a negligible or invalid gain", () => {
    expect(gainLabel(0)).toBeNull();
    expect(gainLabel(0.0003)).toBeNull();
    expect(gainLabel(Number.NaN)).toBeNull();
  });
});

describe("points per hour", () => {
  it("shows the API's share-of-exam per hour as points", () => {
    expect(pointsPerHour(1.05)).toBe("105 points");
    expect(pointsPerHour(0.032)).toBe("3.2 points");
    expect(pointsPerHour(0.01)).toBe("1 point");
    expect(pointsPerHour(0)).toBe("0 points");
    expect(pointsPerHour(Number.NaN)).toBe("0 points");
  });
});

describe("topic notes links", () => {
  it("resolves each topic to its earliest slide chapter anchor", () => {
    const decks = [
      {
        document: { id: "d1", course_id: "c1", kind: "slides", filename: "L1.pdf", page_count: 1, status: "ready", progress: 1, error: null, slide_count: 1, created_at: "" },
        slides: [{ id: "s1", document_id: "d1", page: 1, index_on_page: 0, bbox: [0, 0, 1, 1], number: 1, title: "Intro", text: "a", ocr_used: false }],
      },
      {
        document: { id: "d2", course_id: "c1", kind: "slides", filename: "L2.pdf", page_count: 1, status: "ready", progress: 1, error: null, slide_count: 1, created_at: "" },
        slides: [{ id: "s2", document_id: "d2", page: 1, index_on_page: 0, bbox: [0, 0, 1, 1], number: 1, title: "Bayes", text: "b", ocr_used: false }],
      },
    ] as unknown as Deck[];
    const topics = [
      { id: "t1", slide_ids: ["s2"] },
      { id: "t2", slide_ids: ["missing"] },
    ] as Pick<Topic, "id" | "slide_ids">[];
    const links = buildTopicNotesLinks("c1", decks, topics, buildSlideIndex(decks));
    expect(links.get("t1")).toBe("/courses/c1/notes?chapter=d2#topic-t1");
    expect(links.get("t2")).toBe("/courses/c1/notes");
  });
});
