import { describe, expect, it } from "vitest";
import type { ExplanationSlide, Slide } from "./api";
import { formProblem, isActive, pairRows, sourcesLabel, type ExplainForm } from "./explain";

function slide(id: string, number: number, page = number): Slide {
  return {
    id,
    document_id: "d1",
    page,
    index_on_page: 0,
    bbox: [0, 0, 1, 1],
    number,
    title: `T${number}`,
    text: "x",
    ocr_used: false,
  };
}

function expl(slide_ids: string[], pages: number[]): ExplanationSlide {
  return {
    topic: "Topic",
    title: "Idea",
    explanation: "Plain words.",
    key_terms: [],
    formulas: [],
    example: "",
    slide_ids,
    pages,
    issues: [],
  };
}

const form: ExplainForm = { documentId: "d1", style: "simple", instructions: "", formats: ["pdf"] };

describe("formProblem", () => {
  it("accepts a complete form", () => {
    expect(formProblem(form)).toBeNull();
  });
  it("needs a file, a format, and instructions for the custom style", () => {
    expect(formProblem({ ...form, documentId: "" })).toMatch(/slide file/);
    expect(formProblem({ ...form, formats: [] })).toMatch(/format/);
    expect(formProblem({ ...form, style: "custom", instructions: "  " })).toMatch(/how you want/);
    expect(formProblem({ ...form, style: "custom", instructions: "use cricket examples" })).toBeNull();
  });
  it("caps the instructions", () => {
    expect(formProblem({ ...form, instructions: "x".repeat(1001) })).toMatch(/under 1000/);
  });
});

describe("pairRows", () => {
  const deck = [slide("a", 1), slide("b", 2, 2), slide("c", 3, 2), slide("d", 4, 3)];

  it("pairs original pages with explanation pages, in deck order and without repeats", () => {
    const rows = pairRows([expl(["d", "b", "c"], [2, 3]), expl(["a"], [4, 4])], deck);
    expect(rows[0].sources.map((s) => s.number)).toEqual([2, 3, 4]);
    expect(rows[0].sourcePages).toEqual([2, 3]);
    expect(rows[0].explanationPages).toEqual([2, 3]);
    expect(rows[1].sourcePages).toEqual([1]);
    expect(rows[1].explanationPages).toEqual([4]);
  });

  it("drops cited slides that are gone and copes with missing page info", () => {
    const [row] = pairRows([expl(["gone", "a"], [])], deck);
    expect(row.sources.map((s) => s.id)).toEqual(["a"]);
    expect(row.explanationPages).toEqual([]);
    expect(pairRows([expl(["a"], [5])], deck)[0].explanationPages).toEqual([5]);
  });
});

describe("sourcesLabel", () => {
  it("reads naturally", () => {
    expect(sourcesLabel([])).toBe("");
    expect(sourcesLabel([4])).toBe("Explains slide 4");
    expect(sourcesLabel([2, 3, 7])).toBe("Explains slides 2, 3 and 7");
  });
});

describe("isActive", () => {
  it("is true only while queued or running", () => {
    expect(isActive({ status: "queued" })).toBe(true);
    expect(isActive({ status: "running" })).toBe(true);
    expect(isActive({ status: "done" })).toBe(false);
    expect(isActive({ status: "failed" })).toBe(false);
  });
});
