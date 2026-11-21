import { describe, expect, it } from "vitest";
import { formatScore, highlightSnippet, normaliseQuery, queryTerms } from "./search";

describe("normaliseQuery", () => {
  it("trims, collapses whitespace and drops queries that are too short", () => {
    expect(normaliseQuery("  bayes   rule \n")).toBe("bayes rule");
    expect(normaliseQuery(" a ")).toBe("");
    expect(normaliseQuery("")).toBe("");
    expect(normaliseQuery("x".repeat(600))).toHaveLength(500);
  });
});

describe("queryTerms", () => {
  it("keeps distinct words of 2+ characters, longest first", () => {
    expect(queryTerms("Bayes' rule, a bayes")).toEqual(["bayes", "rule"]);
    expect(queryTerms("P(A|B)")).toEqual([]);
  });
});

describe("highlightSnippet", () => {
  it("marks case-insensitive matches at word starts", () => {
    expect(highlightSnippet("Bayes rule and Bayesian updates", "bayes")).toEqual([
      { text: "Bayes", match: true },
      { text: " rule and ", match: false },
      { text: "Bayes", match: true },
      { text: "ian updates", match: false },
    ]);
  });

  it("does not match inside words", () => {
    expect(highlightSnippet("probability", "ability")).toEqual([{ text: "probability", match: false }]);
  });

  it("treats regex characters in the query literally", () => {
    expect(highlightSnippet("cost (usd) here", "(usd)")).toEqual([
      { text: "cost (", match: false },
      { text: "usd", match: true },
      { text: ") here", match: false },
    ]);
  });

  it("returns the snippet as-is with no usable terms, and nothing for an empty snippet", () => {
    expect(highlightSnippet("text", "a")).toEqual([{ text: "text", match: false }]);
    expect(highlightSnippet("", "bayes")).toEqual([]);
  });
});

describe("formatScore", () => {
  it("shows a clamped percentage", () => {
    expect(formatScore(0.824)).toBe("82%");
    expect(formatScore(1.2)).toBe("100%");
    expect(formatScore(-1)).toBe("0%");
    expect(formatScore(Number.NaN)).toBe("0%");
  });
});
