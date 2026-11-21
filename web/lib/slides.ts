/**
 * Reader helpers for slide regions: which pages get outlines, and where to
 * scroll for a `?slide=N` deep link.
 */
import type { Slide } from "./api";
import { isWholePage, normaliseBbox, slideRangeLabel } from "./citations";

export interface SlideRegion {
  id: string;
  number: number;
  title: string | null;
  /** [x0, y0, x1, y1], 0..1 of the page. */
  bbox: [number, number, number, number];
}

export interface PageSlides {
  /** "Slide 4" or "Slides 5–8"; empty when the page has no slides. */
  label: string;
  /** Draw outlines only when the page holds more than one slide (or a partial one). */
  outlined: boolean;
  regions: SlideRegion[];
}

const WHOLE_PAGE: [number, number, number, number] = [0, 0, 1, 1];

export function pageSlides(slides: readonly Slide[] | undefined): PageSlides {
  if (!slides || slides.length === 0) return { label: "", outlined: false, regions: [] };
  const regions = slides.map((s) => ({
    id: s.id,
    number: s.number,
    title: s.title,
    bbox: normaliseBbox(s.bbox) ?? WHOLE_PAGE,
  }));
  return {
    label: slideRangeLabel(slides.map((s) => s.number)),
    outlined: !isWholePage(slides),
    regions,
  };
}

export function findSlideByNumber(slides: readonly Slide[], number: number): Slide | undefined {
  return slides.find((s) => s.number === number);
}

/**
 * scrollTop that brings a slide region into view: centred when it fits in the
 * viewport, otherwise its top edge a little below the top of the viewport.
 */
export function regionScrollTop({
  pageTop,
  pageHeight,
  bbox,
  viewportHeight,
  margin = 24,
}: {
  /** Offset of the page image from the top of the scroll content. */
  pageTop: number;
  pageHeight: number;
  bbox: readonly number[];
  viewportHeight: number;
  margin?: number;
}): number {
  const b = normaliseBbox(bbox) ?? WHOLE_PAGE;
  const top = pageTop + b[1] * pageHeight;
  const height = (b[3] - b[1]) * pageHeight;
  const target = height + margin * 2 <= viewportHeight ? top - (viewportHeight - height) / 2 : top - margin;
  return Math.max(0, Math.round(target));
}
