import { describe, expect, it } from "vitest";
import type { Slide } from "./api";
import {
  buildSlideIndex,
  citationLinks,
  isWholePage,
  normaliseBbox,
  parseSlideParam,
  slideHref,
  slideRangeLabel,
  slidesByPage,
} from "./citations";

function slide(id: string, number: number, extra: Partial<Slide> = {}): Slide {
  return {
    id,
    document_id: "d1",
    page: number,
    index_on_page: 0,
    bbox: [0, 0, 1, 1],
    number,
    title: null,
    text: "",
    ocr_used: false,
    ...extra,
  };
}

describe("deep links", () => {
  it("builds reader links with the slide number", () => {
    expect(slideHref("d1", 7)).toBe("/documents/d1?slide=7");
    expect(slideHref("a b/c", 1)).toBe("/documents/a%20b%2Fc?slide=1");
  });

  it("parses only positive integer slide params", () => {
    expect(parseSlideParam("12")).toBe(12);
    expect(parseSlideParam(" 3 ")).toBe(3);
    for (const bad of [null, undefined, "", "0", "-1", "1.5", "abc", "1e3", "9999999"]) {
      expect(parseSlideParam(bad)).toBeNull();
    }
  });
});

describe("citationLinks", () => {
  const deckA = { document: { id: "dA", filename: "week1.pdf" }, slides: [slide("a1", 1, { title: "Intro" }), slide("a2", 2)] };
  const deckB = { document: { id: "dB", filename: "week2.pdf" }, slides: [slide("b1", 1), slide("b9", 9)] };

  it("labels single-deck citations 'Slide N' and links to the reader", () => {
    const index = buildSlideIndex([deckA]);
    expect(citationLinks(["a2", "a1"], index)).toEqual([
      { key: "a1", href: "/documents/dA?slide=1", label: "Slide 1", description: "Slide 1: Intro" },
      { key: "a2", href: "/documents/dA?slide=2", label: "Slide 2", description: "Slide 2" },
    ]);
  });

  it("disambiguates decks, sorts by deck then number, dedupes and drops unknown ids", () => {
    const index = buildSlideIndex([deckA, deckB]);
    const links = citationLinks(["b9", "a2", "zzz", "b1", "a2"], index);
    expect(links.map((l) => l.label)).toEqual(["1·2", "2·1", "2·9"]);
    expect(links[2]).toMatchObject({ href: "/documents/dB?slide=9", description: "Slide 9 of week2.pdf" });
  });
});

describe("slide layout helpers", () => {
  it("formats slide ranges", () => {
    expect(slideRangeLabel([])).toBe("");
    expect(slideRangeLabel([4])).toBe("Slide 4");
    expect(slideRangeLabel([6, 5, 8, 7])).toBe("Slides 5–8");
    expect(slideRangeLabel([1, 3])).toBe("Slides 1, 3");
  });

  it("groups slides by page in reading order", () => {
    const s = [
      slide("x2", 2, { page: 1, index_on_page: 1 }),
      slide("x1", 1, { page: 1, index_on_page: 0 }),
      slide("x3", 3, { page: 2 }),
    ];
    const byPage = slidesByPage(s);
    expect(byPage.get(1)!.map((x) => x.id)).toEqual(["x1", "x2"]);
    expect(byPage.get(2)!.map((x) => x.id)).toEqual(["x3"]);
  });

  it("normalises bboxes", () => {
    expect(normaliseBbox([0.5, 0.5, 0, 0])).toEqual([0, 0, 0.5, 0.5]);
    expect(normaliseBbox([-0.1, 0, 1.2, 1])).toEqual([0, 0, 1, 1]);
    expect(normaliseBbox([0.2, 0.2, 0.2, 0.5])).toBeNull();
    expect(normaliseBbox([0, 0, 1])).toBeNull();
    expect(normaliseBbox([0, 0, NaN, 1])).toBeNull();
  });

  it("detects whole-page slides", () => {
    expect(isWholePage([slide("p", 1)])).toBe(true);
    expect(isWholePage([slide("p", 1, { bbox: [0.05, 0.1, 0.5, 0.45] })])).toBe(false);
    expect(isWholePage([slide("p", 1), slide("q", 2)])).toBe(false);
  });
});
