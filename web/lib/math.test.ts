import { describe, expect, it } from "vitest";
import { hasMath, splitMath } from "./math";

describe("splitMath", () => {
  it("returns plain text untouched", () => {
    expect(splitMath("Bayes rule relates conditionals.")).toEqual([
      { type: "text", value: "Bayes rule relates conditionals." },
    ]);
    expect(splitMath("")).toEqual([]);
  });

  it("finds inline $...$ and \\(...\\)", () => {
    expect(splitMath("Mean $\\mu = E[X]$ and \\(\\sigma^2\\).")).toEqual([
      { type: "text", value: "Mean " },
      { type: "math", value: "\\mu = E[X]", display: false },
      { type: "text", value: " and " },
      { type: "math", value: "\\sigma^2", display: false },
      { type: "text", value: "." },
    ]);
  });

  it("finds display $$...$$ and \\[...\\]", () => {
    expect(splitMath("So $$ P(A|B) = \\frac{P(B|A)P(A)}{P(B)} $$ holds")).toEqual([
      { type: "text", value: "So " },
      { type: "math", value: "P(A|B) = \\frac{P(B|A)P(A)}{P(B)}", display: true },
      { type: "text", value: " holds" },
    ]);
    expect(splitMath("\\[x^2\\]")).toEqual([{ type: "math", value: "x^2", display: true }]);
  });

  it("leaves prices and escaped dollars as text", () => {
    expect(hasMath("It costs $5 and $10 per seat")).toBe(false);
    expect(hasMath("Between $ 3 and $ 4")).toBe(false);
    expect(splitMath("A \\$5 fee")).toEqual([{ type: "text", value: "A $5 fee" }]);
  });

  it("treats unclosed delimiters as text", () => {
    expect(splitMath("Open $x + y forever")).toEqual([{ type: "text", value: "Open $x + y forever" }]);
    expect(splitMath("\\(never closed")).toEqual([{ type: "text", value: "\\(never closed" }]);
  });

  it("handles escaped dollars inside maths", () => {
    expect(splitMath("$a\\$b$")).toEqual([{ type: "math", value: "a\\$b", display: false }]);
  });
});
