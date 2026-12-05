/**
 * Coverage report view model.
 *
 * The backend's Coverage lists the slides that are skipped, have no text, or
 * are missing, plus a count of cited slides; every other slide of the course's
 * decks is cited. Slides that are cited but were only attached to their topic
 * by position (the topic model left them out) are shown as "backfilled".
 */
import type { Coverage } from "./api";
import { slideHref, type Deck } from "./citations";

export type CellStatus = "cited" | "backfilled" | "skipped" | "no_text" | "missing";

export const STATUS_ORDER: CellStatus[] = ["cited", "backfilled", "skipped", "no_text", "missing"];

export const STATUS_LABELS: Record<CellStatus, string> = {
  cited: "In the notes",
  backfilled: "In the notes (placed by position)",
  skipped: "Left out on purpose",
  no_text: "No text",
  missing: "Missed",
};

export const STATUS_HINTS: Record<CellStatus, string> = {
  cited: "At least one point in the study notes comes from this slide.",
  backfilled: "In the notes, but put in a topic because of where it sits in the slides.",
  skipped: "Not in the notes, with a reason (for example a title or contents slide).",
  no_text: "No text could be read from this slide (for example a picture only).",
  missing: "Not in the notes and no reason given. Worth reading yourself.",
};

export interface CoverageCell {
  slideId: string;
  number: number;
  title: string | null;
  status: CellStatus;
  reason: string | null;
  href: string;
}

export interface CoverageDeck {
  documentId: string;
  filename: string;
  cells: CoverageCell[];
}

export function coverageDecks(
  coverage: Coverage,
  decks: readonly Deck[],
  backfilledIds: ReadonlySet<string> = new Set(),
): CoverageDeck[] {
  const gaps = new Map<string, { status: CellStatus; reason: string | null }>();
  for (const s of coverage.skipped) gaps.set(s.slide_id, { status: "skipped", reason: s.reason ?? null });
  for (const s of coverage.no_text) gaps.set(s.slide_id, { status: "no_text", reason: s.reason ?? null });
  for (const s of coverage.missing) gaps.set(s.slide_id, { status: "missing", reason: s.reason ?? null });

  return decks.map((d) => ({
    documentId: d.document.id,
    filename: d.document.filename,
    cells: [...d.slides]
      .sort((a, b) => a.number - b.number)
      .map((s) => {
        const gap = gaps.get(s.id);
        const status: CellStatus = gap
          ? gap.status
          : !coverage.generated
            ? "missing"
            : backfilledIds.has(s.id)
              ? "backfilled"
              : "cited";
        return {
          slideId: s.id,
          number: s.number,
          title: s.title,
          status,
          reason: gap?.reason ?? null,
          href: slideHref(d.document.id, s.number),
        };
      }),
  }));
}

export function statusCounts(decks: readonly CoverageDeck[]): Record<CellStatus, number> {
  const counts: Record<CellStatus, number> = { cited: 0, backfilled: 0, skipped: 0, no_text: 0, missing: 0 };
  for (const d of decks) for (const c of d.cells) counts[c.status] += 1;
  return counts;
}

/** 100 -> "100", 97.5 -> "97.5", 33.333 -> "33.3". Never rounds a gap up to 100. */
export function formatPercent(p: number): string {
  if (!Number.isFinite(p)) return "0";
  const clamped = Math.min(100, Math.max(0, p));
  let rounded = Math.round(clamped * 10) / 10;
  if (rounded === 100 && clamped < 100) rounded = 99.9;
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
}

export interface CoverageHeadline {
  cited: number;
  total: number;
  percent: string;
  text: string;
}

/** "N of M slides cited (X%)", where M counts slides with text (as the backend does). */
export function coverageHeadline(coverage: Coverage): CoverageHeadline {
  const cited = coverage.cited_slides;
  const total = coverage.slides_with_text;
  const percent = formatPercent(coverage.percent_cited);
  const noun = total === 1 ? "slide" : "slides";
  return { cited, total, percent, text: `${cited} of ${total} ${noun} covered (${percent}%)` };
}

/** Slide ids that topics attached by position, across all topics. */
export function backfilledSlideIds(topics: readonly { backfilled_slide_ids?: string[] }[]): Set<string> {
  const out = new Set<string>();
  for (const t of topics) for (const id of t.backfilled_slide_ids ?? []) out.add(id);
  return out;
}

export type BucketKey = "cited" | "skipped" | "no_text" | "missing";

export interface CoverageBucket {
  key: BucketKey;
  label: string;
  count: number;
  percent: number;
  anchorId: string;
}

/** Four mutually exclusive buckets across all slides in the course. */
export function coverageBuckets(c: Pick<Coverage, "generated" | "total_slides" | "slides_with_text" | "cited_slides" | "skipped" | "no_text" | "missing">): CoverageBucket[] {
  const skipped = c.skipped.length;
  const noText = c.no_text.length;
  const cited = c.generated ? c.cited_slides : 0;
  const missing = c.generated ? c.missing.length : Math.max(0, c.total_slides - skipped - noText);
  const total = Math.max(c.total_slides, cited + skipped + noText + missing, 1);
  const pct = (n: number) => (n / total) * 100;
  return [
    { key: "cited", label: "Cited", count: cited, percent: pct(cited), anchorId: "coverage-legend" },
    { key: "skipped", label: "Skipped", count: skipped, percent: pct(skipped), anchorId: "gap-left-out-on-purpose" },
    { key: "no_text", label: "No text", count: noText, percent: pct(noText), anchorId: "gap-slides-with-no-text" },
    { key: "missing", label: "Missing", count: missing, percent: pct(missing), anchorId: "gap-missed-slides" },
  ];
}
