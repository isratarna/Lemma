import { describe, expect, it } from "vitest";
import { chapterName, groupByChapter, slidesInChapter } from "./chapters";
import { buildSlideIndex, type Deck } from "./citations";
import type { Slide } from "./api";

function deck(id: string, filename: string, n: number): Deck {
  const slides = Array.from({ length: n }, (_, i) => ({ id: `${id}-s${i + 1}`, number: i + 1, title: null }) as Slide);
  return { document: { id, filename }, slides };
}

const decks = [deck("a", "Chapter 1 - Intro.pdf", 3), deck("b", "Week 2.pptx", 2)];
const index = buildSlideIndex(decks);

describe("chapterName", () => {
  it("drops the file extension", () => {
    expect(chapterName("Chapter 10 - Storage and File Structure.pdf")).toBe("Chapter 10 - Storage and File Structure");
    expect(chapterName("Week 2.PPTX")).toBe("Week 2");
  });
  it("keeps a name that is only an extension", () => {
    expect(chapterName(".pdf")).toBe(".pdf");
  });
});

describe("groupByChapter", () => {
  const topics = [
    { id: "t1", slide_ids: ["a-s1", "a-s2"] },
    { id: "t2", slide_ids: ["a-s3", "b-s1"] },
    { id: "t3", slide_ids: ["b-s2"] },
    { id: "t4", slide_ids: ["gone"] },
  ];

  it("puts each topic in every chapter holding one of its slides, in deck order", () => {
    const chapters = groupByChapter(decks, topics, (t) => t.slide_ids, index);
    expect(chapters.map((c) => [c.documentId, c.name, c.slideCount, c.items.map((t) => t.id)])).toEqual([
      ["a", "Chapter 1 - Intro", 3, ["t1", "t2"]],
      ["b", "Week 2", 2, ["t2", "t3"]],
      ["", "Other", 0, ["t4"]],
    ]);
  });

  it("leaves out an empty Other chapter", () => {
    const chapters = groupByChapter(decks, topics.slice(0, 3), (t) => t.slide_ids, index);
    expect(chapters.map((c) => c.documentId)).toEqual(["a", "b"]);
  });

  it("keeps chapters that have no topics", () => {
    const chapters = groupByChapter(decks, [topics[0]], (t) => t.slide_ids, index);
    expect(chapters.map((c) => c.items.length)).toEqual([1, 0]);
  });
});

describe("slidesInChapter", () => {
  it("keeps only the slides of one deck", () => {
    expect(slidesInChapter(["a-s3", "b-s1", "nope"], index, "b")).toEqual(["b-s1"]);
  });
});
