/** How a graded quiz answer is shown: partial credit, marks, the end-of-quiz summary. */
import type { AttemptOut, KnowledgeChange, Quiz, QuizItem } from "./api-types";

export type CreditLevel = "correct" | "partial" | "wrong" | "none";

/** credit >= 0.8 is "correct" and credit < 0.5 files a mistake card (see the API). */
export function creditLevel(credit: number, method?: AttemptOut["method"]): CreditLevel {
  if (method === "empty") return "none";
  if (credit >= 0.8) return "correct";
  if (credit >= 0.5) return "partial";
  if (credit > 0) return "wrong";
  return "none";
}

export const CREDIT_LABEL: Record<CreditLevel, string> = {
  correct: "Correct",
  partial: "Partly correct",
  wrong: "Mostly wrong",
  none: "No credit",
};

export function creditPercent(credit: number): string {
  if (!Number.isFinite(credit)) return "0%";
  return `${Math.round(Math.min(1, Math.max(0, credit)) * 100)}%`;
}

function trim(n: number): string {
  return String(Math.round(n * 100) / 100);
}

/** "1.5 of 2 marks", or just the percentage when the question has no marks. */
export function marksAwarded(credit: number, marks: number | null | undefined): string {
  if (marks && marks > 0) return `${trim(credit * marks)} of ${trim(marks)} ${marks === 1 ? "mark" : "marks"}`;
  return creditPercent(credit);
}

/** Change in how well a topic is known, in percentage points: "+12 points". */
export function knowledgeDelta(k: Pick<KnowledgeChange, "p_known_before" | "p_known_after">): string {
  const pts = Math.round((k.p_known_after - k.p_known_before) * 100);
  if (pts === 0) return "no change";
  return `${pts > 0 ? "+" : "−"}${Math.abs(pts)} ${Math.abs(pts) === 1 ? "point" : "points"}`;
}

export interface TopicResult {
  topicId: string;
  meanCredit: number;
  items: number;
}

export interface QuizTally {
  total: number;
  answered: number;
  correct: number;
  partial: number;
  wrong: number;
  /** Mean best credit over answered items (0 when none). */
  meanCredit: number;
  marksEarned: number;
  marksTotal: number;
  /** Weakest topics first. */
  byTopic: TopicResult[];
}

export function itemBestCredit(item: Pick<QuizItem, "attempts" | "best_credit">): number | null {
  if (item.attempts.length > 0) return Math.max(...item.attempts.map((a) => a.credit));
  return item.best_credit;
}

export function quizTally(quiz: Pick<Quiz, "items">): QuizTally {
  let answered = 0;
  let correct = 0;
  let partial = 0;
  let wrong = 0;
  let sum = 0;
  let earned = 0;
  let marksTotal = 0;
  const topics = new Map<string, { sum: number; n: number }>();
  for (const item of quiz.items) {
    const best = itemBestCredit(item);
    marksTotal += item.marks ?? 0;
    if (best === null) continue;
    answered += 1;
    sum += best;
    earned += best * (item.marks ?? 0);
    const level = creditLevel(best);
    if (level === "correct") correct += 1;
    else if (level === "partial") partial += 1;
    else wrong += 1;
    for (const t of item.topic_ids) {
      const e = topics.get(t) ?? { sum: 0, n: 0 };
      e.sum += best;
      e.n += 1;
      topics.set(t, e);
    }
  }
  return {
    total: quiz.items.length,
    answered,
    correct,
    partial,
    wrong,
    meanCredit: answered ? sum / answered : 0,
    marksEarned: earned,
    marksTotal,
    byTopic: [...topics.entries()]
      .map(([topicId, e]) => ({ topicId, meanCredit: e.sum / e.n, items: e.n }))
      .sort((a, b) => a.meanCredit - b.meanCredit || a.topicId.localeCompare(b.topicId)),
  };
}

/** Index of the first unanswered item at or after `from`, wrapping; -1 when all are answered. */
export function nextUnanswered(
  items: readonly Pick<QuizItem, "attempts" | "best_credit">[],
  from = 0,
): number {
  const n = items.length;
  for (let i = 0; i < n; i++) {
    const idx = (from + i) % n;
    if (itemBestCredit(items[idx]) === null) return idx;
  }
  return -1;
}
