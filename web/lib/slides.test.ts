import { describe, expect, it } from "vitest";
import type { Slide } from "./api";
import { findSlideByNumber, pageSlides, regionScrollTop } from "./slides";

function slide(number: number, bbox: Slide["bbox"], extra: Partial<Slide> = {}): Slide {
  return {
    id: `s${number}`,
    document_id: "d1",
    page: 1,
    index_on_page: 0,
    bbox,
    number,
    title: null,
    text: "",
    ocr_used: false,
    ...extra,
  };
}

describe("pageSlides", () => {
  it("labels a one-slide page without outlines", () => {
    const p = pageSlides([slide(3, [0, 0, 1, 1])]);
    expect(p).toMatchObject({ label: "Slide 3", outlined: false });
    expect(p.regions).toHaveLength(1);
  });

  it("outlines every region on a page with several slides", () => {
    const p = pageSlides([
      slide(5, [0.05, 0.1, 0.48, 0.45]),
      slide(6, [0.52, 0.1, 0.95, 0.45]),
      slide(7, [0.05, 0.55, 0.48, 0.9]),
      slide(8, [0.52, 0.55, 0.95, 0.9]),
    ]);
    expect(p.label).toBe("Slides 5–8");
    expect(p.outlined).toBe(true);
    expect(p.regions.map((r) => r.number)).toEqual([5, 6, 7, 8]);
  });

  it("outlines a single slide that covers only part of the page", () => {
    expect(pageSlides([slide(1, [0.1, 0.1, 0.9, 0.5])]).outlined).toBe(true);
  });

  it("falls back to the whole page for a broken bbox", () => {
    const p = pageSlides([slide(2, [0.5, 0.5, 0.5, 0.5]), slide(3, [0, 0, 1, 0.5])]);
    expect(p.regions[0].bbox).toEqual([0, 0, 1, 1]);
  });

  it("is empty for a page without slides", () => {
    expect(pageSlides(undefined)).toEqual({ label: "", outlined: false, regions: [] });
  });
});

describe("findSlideByNumber", () => {
  it("finds by deck-wide number", () => {
    const slides = [slide(1, [0, 0, 1, 1]), slide(2, [0, 0, 1, 1])];
    expect(findSlideByNumber(slides, 2)?.id).toBe("s2");
    expect(findSlideByNumber(slides, 9)).toBeUndefined();
  });
});

describe("regionScrollTop", () => {
  it("centres a region that fits in the viewport", () => {
    // Region spans 500..700 (200 px) in a 600 px viewport -> top at 500 - 200.
    expect(
      regionScrollTop({ pageTop: 400, pageHeight: 1000, bbox: [0, 0.1, 1, 0.3], viewportHeight: 600 }),
    ).toBe(300);
  });

  it("aligns the top of a region taller than the viewport, with a margin", () => {
    expect(
      regionScrollTop({ pageTop: 400, pageHeight: 1000, bbox: [0, 0, 1, 1], viewportHeight: 600, margin: 20 }),
    ).toBe(380);
  });

  it("never returns a negative scroll position", () => {
    expect(regionScrollTop({ pageTop: 0, pageHeight: 100, bbox: [0, 0, 1, 0.1], viewportHeight: 800 })).toBe(0);
  });
});
