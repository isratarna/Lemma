import { describe, expect, it } from "vitest";
import type { AttemptOut, QuizItem } from "./api-types";
import {
  CREDIT_LABEL,
  creditLevel,
  creditPercent,
  knowledgeDelta,
  marksAwarded,
  nextUnanswered,
  quizTally,
} from "./grading";

const attempt = (credit: number): AttemptOut => ({
  id: `a${credit}`,
  quiz_item_id: null,
  question_id: null,
  answer: "x",
  credit,
  correct: credit >= 0.8,
  method: "rubric",
  feedback: "",
  answered_at: "2026-11-24T10:00:00Z",
});

const item = (n: number, credits: number[], marks: number | null = 2, topics: string[] = []): QuizItem => ({
  id: `i${n}`,
  position: n,
  source: "generated",
  question_id: null,
  prompt: `Q${n}`,
  marks,
  topic_ids: topics,
  answer_kind: "text",
  slide_ids: [],
  attempts: credits.map(attempt),
  best_credit: credits.length ? Math.max(...credits) : null,
  reference_answer: null,
  final_answer: null,
  verdict: null,
});

describe("credit display", () => {
  it("uses the API's thresholds: 0.8 correct, below 0.5 files a mistake", () => {
    expect(creditLevel(1)).toBe("correct");
    expect(creditLevel(0.8)).toBe("correct");
    expect(creditLevel(0.79)).toBe("partial");
    expect(creditLevel(0.5)).toBe("partial");
    expect(creditLevel(0.49)).toBe("wrong");
    expect(creditLevel(0)).toBe("none");
    expect(creditLevel(0.9, "empty")).toBe("none");
    expect(CREDIT_LABEL.partial).toBe("Partly correct");
  });

  it("formats percentages and clamps out-of-range values", () => {
    expect(creditPercent(0.666)).toBe("67%");
    expect(creditPercent(1.4)).toBe("100%");
    expect(creditPercent(-1)).toBe("0%");
    expect(creditPercent(Number.NaN)).toBe("0%");
  });

  it("shows partial credit as marks when the question has them", () => {
    expect(marksAwarded(0.75, 2)).toBe("1.5 of 2 marks");
    expect(marksAwarded(1, 1)).toBe("1 of 1 mark");
    expect(marksAwarded(0.333, 3)).toBe("1 of 3 marks");
    expect(marksAwarded(0.5, null)).toBe("50%");
    expect(marksAwarded(0.5, 0)).toBe("50%");
  });

  it("describes a topic's change in percentage points", () => {
    expect(knowledgeDelta({ p_known_before: 0.2, p_known_after: 0.43 })).toBe("+23 points");
    expect(knowledgeDelta({ p_known_before: 0.5, p_known_after: 0.49 })).toBe("−1 point");
    expect(knowledgeDelta({ p_known_before: 0.5, p_known_after: 0.5 })).toBe("no change");
  });
});

describe("quiz summary", () => {
  it("tallies answered items by their best attempt", () => {
    const t = quizTally({
      items: [
        item(1, [0.2, 1], 2, ["t1"]), // retried: best counts
        item(2, [0.6], 4, ["t1", "t2"]),
        item(3, [0], 2, ["t2"]),
        item(4, [], 2, ["t2"]), // unanswered
      ],
    });
    expect(t.total).toBe(4);
    expect(t.answered).toBe(3);
    expect(t.correct).toBe(1);
    expect(t.partial).toBe(1);
    expect(t.wrong).toBe(1);
    expect(t.meanCredit).toBeCloseTo((1 + 0.6 + 0) / 3);
    expect(t.marksEarned).toBeCloseTo(2 + 2.4);
    expect(t.marksTotal).toBe(10);
  });

  it("lists the weakest topics first", () => {
    const t = quizTally({
      items: [item(1, [1], 2, ["strong"]), item(2, [0.2], 2, ["weak"]), item(3, [0.6], 2, ["strong", "weak"])],
    });
    expect(t.byTopic.map((x) => x.topicId)).toEqual(["weak", "strong"]);
    expect(t.byTopic[0].meanCredit).toBeCloseTo(0.4);
    expect(t.byTopic[1].meanCredit).toBeCloseTo(0.8);
  });

  it("handles an unanswered quiz without dividing by zero", () => {
    const t = quizTally({ items: [item(1, []), item(2, [])] });
    expect(t.answered).toBe(0);
    expect(t.meanCredit).toBe(0);
    expect(t.byTopic).toEqual([]);
  });

  it("finds the next unanswered item, wrapping round", () => {
    const items = [item(1, [1]), item(2, []), item(3, [0.5]), item(4, [])];
    expect(nextUnanswered(items, 0)).toBe(1);
    expect(nextUnanswered(items, 2)).toBe(3);
    expect(nextUnanswered(items, 4)).toBe(1);
    expect(nextUnanswered([item(1, [1])], 0)).toBe(-1);
    expect(nextUnanswered([], 0)).toBe(-1);
  });
});
