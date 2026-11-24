/** Chart data and honest wording for the past-paper trends page. */
import type { Backtest, TopicTrend, TrendDirection, Trends } from "./api-types";

export const DIRECTION_LABEL: Record<TrendDirection, string> = {
  rising: "Rising",
  steady: "Steady",
  falling: "Falling",
};

/** A glyph that also reads without colour. */
export const DIRECTION_GLYPH: Record<TrendDirection, string> = {
  rising: "↗",
  steady: "→",
  falling: "↘",
};

export function sharePercent(share: number): string {
  if (!Number.isFinite(share)) return "0%";
  const pct = share * 100;
  if (pct > 0 && pct < 1) return "<1%";
  return `${Math.round(pct)}%`;
}

export interface ChartRow {
  topicId: string;
  name: string;
  share: number;
  /** Bar length 0..1 relative to the largest share on the chart. */
  bar: number;
  marks: number;
  direction: TrendDirection;
  papersWith: number;
  /** Marks share of this topic in each sitting, oldest first (for the sparkline). */
  series: number[];
}

/** One topic's share of each sitting's marks, ordered by (year, sitting). */
export function topicSeries(trends: Trends, topicId: string): number[] {
  return [...trends.papers]
    .filter((p) => p.total_marks > 0)
    .sort((a, b) => a.year - b.year || a.sitting - b.sitting)
    .map((p) => (p.marks_by_topic[topicId] ?? 0) / p.total_marks);
}

/** Topics by share of all marks, biggest first (ties by name), with bar lengths. */
export function chartRows(trends: Trends): ChartRow[] {
  const sorted = [...trends.topics].sort(
    (a, b) => b.marks_share - a.marks_share || a.name.localeCompare(b.name),
  );
  const max = Math.max(0, ...sorted.map((t) => t.marks_share));
  return sorted.map((t) => ({
    topicId: t.topic_id,
    name: t.name,
    share: t.marks_share,
    bar: max > 0 ? t.marks_share / max : 0,
    marks: t.total_marks,
    direction: t.direction,
    papersWith: t.papers_with_topic,
    series: topicSeries(trends, t.topic_id),
  }));
}

export interface LikelyRow {
  topicId: string;
  name: string;
  rank: number;
  /** 0..1 relative to the top-ranked topic: a ranking score, not a probability. */
  relative: number;
  reason: string;
}

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

export function likelyReason(t: TopicTrend, nSittings: number): string {
  const parts = [`${DIRECTION_LABEL[t.direction].toLowerCase()} trend`];
  parts.push(`in ${t.papers_with_topic} of ${plural(nSittings, "sitting")}`);
  if (t.sittings_since_seen === 0) parts.push("in the latest paper");
  else if (t.sittings_since_seen && t.sittings_since_seen > 0)
    parts.push(`not in the last ${plural(t.sittings_since_seen, "sitting")}`);
  return parts.join(", ");
}

/** The top `limit` topics by predict score. Topics never seen in a paper are left out. */
export function likelyNext(trends: Trends, limit = 5): LikelyRow[] {
  const ranked = [...trends.topics]
    .filter((t) => t.papers_with_topic > 0)
    .sort((a, b) => b.predict_score - a.predict_score || a.rank - b.rank || a.name.localeCompare(b.name))
    .slice(0, limit);
  const top = ranked[0]?.predict_score ?? 0;
  return ranked.map((t, i) => ({
    topicId: t.topic_id,
    name: t.name,
    rank: i + 1,
    relative: top > 0 ? Math.max(0, t.predict_score) / top : 0,
    reason: likelyReason(t, trends.n_sittings),
  }));
}

const pct = (v: number) => `${Math.round(v * 100)}%`;

export interface BacktestNumbers {
  folds: number;
  k: number;
  precision: string;
  baselinePrecision: string;
  randomPrecision: string;
  recall: string;
  /** How the model compares with the "most marks overall" baseline. */
  verdict: "better" | "same" | "worse" | "too_few";
}

export function backtestNumbers(bt: Backtest): BacktestNumbers {
  const folds = bt.folds.length;
  const diff = bt.mean_precision - bt.baseline_mean_precision;
  return {
    folds,
    k: bt.k,
    precision: pct(bt.mean_precision),
    baselinePrecision: pct(bt.baseline_mean_precision),
    randomPrecision: pct(bt.random_mean_precision),
    recall: pct(bt.mean_recall),
    verdict: folds < 3 ? "too_few" : diff > 0.02 ? "better" : diff < -0.02 ? "worse" : "same",
  };
}

/**
 * The caption under the backtest. It states what was measured, how few papers
 * it rests on, and does not claim a win the numbers don't show.
 */
export function backtestCaption(bt: Backtest): string {
  const n = backtestNumbers(bt);
  if (n.folds === 0) {
    return "Not enough dated past papers to run a backtest yet. It needs at least two papers from different sittings.";
  }
  const how =
    `Backtest: for each of ${plural(n.folds, "paper")}, the model saw only earlier sittings, picked its top ${n.k} topics, ` +
    `and was scored on how many of them the held-out paper really examined.`;
  const result =
    `It averaged ${n.precision} precision, against ${n.baselinePrecision} for always picking the topics with the most marks overall ` +
    `and ${n.randomPrecision} for picking at random.`;
  const honesty: Record<BacktestNumbers["verdict"], string> = {
    too_few: ` With only ${plural(n.folds, "paper")} this is an anecdote, not a measurement: do not read much into it.`,
    better: ` That is ahead of the baseline, but with ${plural(n.folds, "paper")} the gap is within what chance could produce.`,
    same: " That is no better than the simple baseline, so treat the ranking as a hint about recent papers, not a forecast.",
    worse: " That is worse than the simple baseline, so do not rely on the ranking for this course yet.",
  };
  return `${how} ${result}${honesty[n.verdict]}`;
}
