/**
 * Chapters: each uploaded slide deck is one chapter.
 *
 * Topics and study-note sections are built course-wide and only carry slide
 * ids, so a topic is placed in every chapter that holds at least one of its
 * slides (usually just one). Students browse topics chapter by chapter.
 */
import type { Deck, SlideIndex } from "./citations";

export interface Chapter<T> {
  /** The deck's document id, or "" for items whose slides are in no known deck. */
  documentId: string;
  name: string;
  slideCount: number;
  items: T[];
}

/** "Chapter 10 - Storage.pdf" -> "Chapter 10 - Storage". */
export function chapterName(filename: string): string {
  const name = filename.replace(/\.(pdf|pptx?)$/i, "").trim();
  return name || filename;
}

/** The slide ids among `slideIds` that belong to one deck. */
export function slidesInChapter(slideIds: readonly string[], index: SlideIndex, documentId: string): string[] {
  return slideIds.filter((id) => index.byId.get(id)?.documentId === documentId);
}

/**
 * Items grouped by chapter, in deck (upload) order. An item appears in every
 * chapter that holds one of its slides; items with no known slide go in a
 * trailing "Other" chapter, which is left out when empty. Item order is kept.
 */
export function groupByChapter<T>(
  decks: readonly Deck[],
  items: readonly T[],
  slideIdsOf: (item: T) => readonly string[],
  index: SlideIndex,
): Chapter<T>[] {
  const chapters: Chapter<T>[] = decks.map((d) => ({
    documentId: d.document.id,
    name: chapterName(d.document.filename),
    slideCount: d.slides.length,
    items: [],
  }));
  const byDoc = new Map(chapters.map((c) => [c.documentId, c]));
  const other: Chapter<T> = { documentId: "", name: "Other", slideCount: 0, items: [] };
  for (const item of items) {
    const docs = new Set<string>();
    for (const id of slideIdsOf(item)) {
      const ref = index.byId.get(id);
      if (ref && byDoc.has(ref.documentId)) docs.add(ref.documentId);
    }
    if (docs.size === 0) other.items.push(item);
    for (const doc of docs) byDoc.get(doc)!.items.push(item);
  }
  return other.items.length > 0 ? [...chapters, other] : chapters;
}
