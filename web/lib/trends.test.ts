import { describe, expect, it } from "vitest";
import type { Backtest, TopicTrend, Trends } from "./api-types";
import { backtestCaption, backtestNumbers, chartRows, likelyNext, sharePercent, topicSeries } from "./trends";

const topic = (id: string, over: Partial<TopicTrend> = {}): TopicTrend => ({
  topic_id: id,
  name: id.toUpperCase(),
  rank: 1,
  papers_with_topic: 2,
  frequency: 0.5,
  total_marks: 10,
  marks_share: 0.2,
  trend_score: 0,
  trend_slope: 0,
  direction: "steady",
  last_seen: [2020, 0],
  sittings_since_seen: 0,
  predict_score: 0.5,
  ...over,
});

const trends = (topics: TopicTrend[]): Trends => ({
  course_id: "c",
  n_papers: 3,
  n_sittings: 3,
  total_marks: 300,
  unmapped_marks_share: 0,
  half_life_sittings: 3,
  papers: [
    { document_id: "p2", filename: "b", year: 2021, term: null, exam_type: null, sitting: 0, questions: 4, total_marks: 100, marks_by_topic: { a: 50 } },
    { document_id: "p1", filename: "a", year: 2020, term: null, exam_type: null, sitting: 0, questions: 4, total_marks: 100, marks_by_topic: { a: 20, b: 80 } },
    { document_id: "p0", filename: "z", year: 2022, term: null, exam_type: null, sitting: 0, questions: 4, total_marks: 0, marks_by_topic: {} },
  ],
  papers_skipped: [],
  topics,
  exam_weights: {},
});

describe("trend chart rows", () => {
  it("sorts by marks share and scales bars to the largest", () => {
    const rows = chartRows(trends([topic("a", { marks_share: 0.1 }), topic("b", { marks_share: 0.4 }), topic("c", { marks_share: 0.2 })]));
    expect(rows.map((r) => r.topicId)).toEqual(["b", "c", "a"]);
    expect(rows.map((r) => r.bar)).toEqual([1, 0.5, 0.25]);
  });

  it("breaks ties by name and survives all-zero shares", () => {
    const rows = chartRows(trends([topic("b", { marks_share: 0, name: "Beta" }), topic("a", { marks_share: 0, name: "Alpha" })]));
    expect(rows.map((r) => r.name)).toEqual(["Alpha", "Beta"]);
    expect(rows.every((r) => r.bar === 0)).toBe(true);
  });

  it("builds a per-sitting share series, oldest first, skipping papers without marks", () => {
    const t = trends([topic("a")]);
    expect(topicSeries(t, "a")).toEqual([0.2, 0.5]);
    expect(topicSeries(t, "b")).toEqual([0.8, 0]);
    expect(topicSeries(t, "none")).toEqual([0, 0]);
  });

  it("formats shares without rounding small ones to zero", () => {
    expect(sharePercent(0.234)).toBe("23%");
    expect(sharePercent(0.004)).toBe("<1%");
    expect(sharePercent(0)).toBe("0%");
  });
});

describe("likely next exam", () => {
  it("ranks by predict score, skips never-seen topics and scales relative to the top", () => {
    const rows = likelyNext(
      trends([
        topic("a", { predict_score: 0.2 }),
        topic("b", { predict_score: 0.8, direction: "rising" }),
        topic("c", { predict_score: 0.9, papers_with_topic: 0 }),
      ]),
    );
    expect(rows.map((r) => r.topicId)).toEqual(["b", "a"]);
    expect(rows[0].rank).toBe(1);
    expect(rows[0].relative).toBe(1);
    expect(rows[1].relative).toBeCloseTo(0.25);
    expect(rows[0].reason).toMatch(/rising trend/);
  });

  it("limits the list and says how long a topic has been missing", () => {
    const rows = likelyNext(trends([topic("a", { sittings_since_seen: 2 }), topic("b"), topic("c")]), 2);
    expect(rows).toHaveLength(2);
    expect(likelyNext(trends([topic("a", { sittings_since_seen: 2 })]))[0].reason).toContain("not in the last 2 sittings");
  });
});

const bt = (over: Partial<Backtest> = {}, folds = 4): Backtest => ({
  course_id: "c",
  k: 3,
  mode: "rolling",
  folds: Array.from({ length: folds }, () => ({}) as Backtest["folds"][number]),
  mean_precision: 0.6,
  mean_recall: 0.4,
  baseline_mean_precision: 0.5,
  baseline_mean_recall: 0.33,
  random_mean_precision: 0.25,
  topic_names: {},
  ...over,
});

describe("backtest wording", () => {
  it("reports the numbers", () => {
    expect(backtestNumbers(bt())).toMatchObject({ folds: 4, k: 3, precision: "60%", baselinePrecision: "50%", randomPrecision: "25%", recall: "40%", verdict: "better" });
  });

  it("does not claim a win with too few papers", () => {
    const n = backtestNumbers(bt({}, 2));
    expect(n.verdict).toBe("too_few");
    expect(backtestCaption(bt({}, 2))).toMatch(/anecdote/);
  });

  it("says so when it is no better than the baseline, or worse", () => {
    expect(backtestNumbers(bt({ mean_precision: 0.5 })).verdict).toBe("same");
    expect(backtestCaption(bt({ mean_precision: 0.5 }))).toMatch(/no better than the simple baseline/);
    expect(backtestCaption(bt({ mean_precision: 0.3 }))).toMatch(/worse than the simple baseline/);
  });

  it("caveats even a good result, and handles no folds", () => {
    expect(backtestCaption(bt())).toMatch(/within what chance could produce/);
    expect(backtestCaption(bt({}, 0))).toMatch(/Not enough dated past papers/);
  });
});
