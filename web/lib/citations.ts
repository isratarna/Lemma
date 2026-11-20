/**
 * Slide citations and deep links.
 *
 * Every citation in the app points at `/documents/{id}?slide=N`, which the
 * reader scrolls to and briefly highlights. Study notes and topics only carry
 * slide ids, so a course-wide index maps ids to (deck, number).
 */
import type { Document, Slide } from "./api";

export function slideHref(documentId: string, number: number): string {
  return `/documents/${encodeURIComponent(documentId)}?slide=${number}`;
}

/** `?slide=` value -> slide number, or null if absent or not a positive integer. */
export function parseSlideParam(raw: string | null | undefined): number | null {
  if (raw == null) return null;
  const value = raw.trim();
  if (!/^\d{1,6}$/.test(value)) return null;
  const n = Number(value);
  return n >= 1 ? n : null;
}

export interface Deck {
  document: Pick<Document, "id" | "filename">;
  slides: Slide[];
}

export interface SlideRef {
  id: string;
  documentId: string;
  number: number;
  title: string | null;
  /** 1-based position of the deck in the course (for disambiguating chips). */
  deck: number;
  filename: string;
}

export interface SlideIndex {
  byId: Map<string, SlideRef>;
  deckCount: number;
}

export function buildSlideIndex(decks: Deck[]): SlideIndex {
  const byId = new Map<string, SlideRef>();
  decks.forEach((d, i) => {
    for (const s of d.slides) {
      byId.set(s.id, {
        id: s.id,
        documentId: d.document.id,
        number: s.number,
        title: s.title,
        deck: i + 1,
        filename: d.document.filename,
      });
    }
  });
  return { byId, deckCount: decks.length };
}

export interface CitationLink {
  key: string;
  href: string;
  /** Short visible text: "Slide 4", or "2·4" (deck 2, slide 4) in multi-deck courses. */
  label: string;
  /** Full text for screen readers and tooltips. */
  description: string;
}

export function citationFor(ref: SlideRef, deckCount: number): CitationLink {
  const title = ref.title ? `: ${ref.title}` : "";
  return {
    key: ref.id,
    href: slideHref(ref.documentId, ref.number),
    label: deckCount > 1 ? `${ref.deck}·${ref.number}` : `Slide ${ref.number}`,
    description:
      deckCount > 1
        ? `Slide ${ref.number} of ${ref.filename}${title}`
        : `Slide ${ref.number}${title}`,
  };
}

/** Citation links for slide ids: unknown ids dropped, duplicates removed, in deck order. */
export function citationLinks(slideIds: readonly string[], index: SlideIndex): CitationLink[] {
  const seen = new Set<string>();
  const refs: SlideRef[] = [];
  for (const id of slideIds) {
    if (seen.has(id)) continue;
    seen.add(id);
    const ref = index.byId.get(id);
    if (ref) refs.push(ref);
  }
  refs.sort((a, b) => a.deck - b.deck || a.number - b.number);
  return refs.map((r) => citationFor(r, index.deckCount));
}

/** "Slides 5–8" style label for the slides on one page. */
export function slideRangeLabel(numbers: readonly number[]): string {
  if (numbers.length === 0) return "";
  const sorted = [...numbers].sort((a, b) => a - b);
  if (sorted.length === 1) return `Slide ${sorted[0]}`;
  const contiguous = sorted.every((n, i) => i === 0 || n === sorted[i - 1] + 1);
  return contiguous
    ? `Slides ${sorted[0]}–${sorted[sorted.length - 1]}`
    : `Slides ${sorted.join(", ")}`;
}

/** Slides grouped by page (each group sorted by index on the page). */
export function slidesByPage(slides: readonly Slide[]): Map<number, Slide[]> {
  const map = new Map<number, Slide[]>();
  for (const s of slides) {
    const list = map.get(s.page);
    if (list) list.push(s);
    else map.set(s.page, [s]);
  }
  for (const list of map.values()) list.sort((a, b) => a.index_on_page - b.index_on_page);
  return map;
}

/** Clamp a bbox to 0..1 and fix inverted corners; null if it has no area. */
export function normaliseBbox(
  bbox: readonly number[] | null | undefined,
): [number, number, number, number] | null {
  if (!bbox || bbox.length !== 4 || !bbox.every((v) => Number.isFinite(v))) return null;
  const c = (v: number) => Math.min(1, Math.max(0, v));
  const x0 = c(Math.min(bbox[0], bbox[2]));
  const x1 = c(Math.max(bbox[0], bbox[2]));
  const y0 = c(Math.min(bbox[1], bbox[3]));
  const y1 = c(Math.max(bbox[1], bbox[3]));
  if (x1 - x0 <= 0 || y1 - y0 <= 0) return null;
  return [x0, y0, x1, y1];
}

/** True when a page holds a single slide covering (nearly) the whole page. */
export function isWholePage(slides: readonly Slide[]): boolean {
  if (slides.length !== 1) return false;
  const b = normaliseBbox(slides[0].bbox);
  return !b || (b[0] <= 0.02 && b[1] <= 0.02 && b[2] >= 0.98 && b[3] >= 0.98);
}
