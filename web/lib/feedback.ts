/**
 * Note-checker feedback: grouping by pad, ordering, counts and staleness.
 *
 * This module must stay independent of the margin-note store and pad code: the
 * checker's feedback is shown next to the pads and never written into them
 * (feedback.test.ts checks that no reader pad module is imported here).
 */
import type { Side } from "./api";
import type { FeedbackSeverity, NoteFeedback, NoteFeedbackSummary } from "./api-types";

export const padKey = (page: number, side: Side) => `${page}:${side}`;

const SEVERITY_RANK: Record<FeedbackSeverity, number> = { error: 0, warning: 1, info: 2 };

export const SEVERITY_LABEL: Record<FeedbackSeverity, string> = {
  error: "Mistake",
  warning: "Check this",
  info: "Note",
};

/** A text mark per severity so it reads without colour. */
export const SEVERITY_MARK: Record<FeedbackSeverity, string> = { error: "✕", warning: "!", info: "i" };

export function severityRank(s: FeedbackSeverity): number {
  return SEVERITY_RANK[s] ?? 3;
}

/** Newest check first isn't useful on a pad: mistakes first, then warnings, then notes; OK items last. */
export function compareFeedback(a: NoteFeedback, b: NoteFeedback): number {
  const okA = a.status === "ok" ? 1 : 0;
  const okB = b.status === "ok" ? 1 : 0;
  return (
    okA - okB ||
    severityRank(a.severity) - severityRank(b.severity) ||
    Number(a.stale) - Number(b.stale) ||
    a.created_at.localeCompare(b.created_at) ||
    a.id.localeCompare(b.id)
  );
}

export interface GroupOptions {
  includeDismissed?: boolean;
}

/** Feedback grouped by pad (`page:side`), each group in display order. Dismissed items are hidden unless asked for. */
export function groupFeedback(
  items: readonly NoteFeedback[],
  { includeDismissed = false }: GroupOptions = {},
): Map<string, NoteFeedback[]> {
  const groups = new Map<string, NoteFeedback[]>();
  for (const item of items) {
    if (item.dismissed && !includeDismissed) continue;
    const key = padKey(item.page, item.side);
    const list = groups.get(key);
    if (list) list.push(item);
    else groups.set(key, [item]);
  }
  for (const list of groups.values()) list.sort(compareFeedback);
  return groups;
}

export interface FeedbackCounts {
  /** Live mistakes: not dismissed, not out of date, status not "ok", severity "error". */
  issues: number;
  /** Live warnings (severity "warning"), counted the way the course summary counts them. */
  warnings: number;
  uncertain: number;
  ok: number;
  /** Open items whose pad changed after the check. */
  stale: number;
  /** Open items, whatever their status. */
  open: number;
  dismissed: number;
}

export function feedbackCounts(items: readonly NoteFeedback[]): FeedbackCounts {
  const c: FeedbackCounts = { issues: 0, warnings: 0, uncertain: 0, ok: 0, stale: 0, open: 0, dismissed: 0 };
  for (const f of items) {
    if (f.dismissed) {
      c.dismissed += 1;
      continue;
    }
    c.open += 1;
    if (f.stale) {
      // Out-of-date findings are counted on their own, like the course summary does.
      c.stale += 1;
      continue;
    }
    if (f.status === "ok") c.ok += 1;
    else if (f.status === "uncertain") c.uncertain += 1;
    else if (f.severity === "error") c.issues += 1;
    else if (f.severity === "warning") c.warnings += 1;
  }
  return c;
}

/** Per-page totals for the page label ("2 checker notes"): open items that are not "ok". */
export function pageNoteCount(items: readonly NoteFeedback[], page: number): number {
  return items.filter((f) => f.page === page && !f.dismissed && f.status !== "ok").length;
}

/**
 * Whether feedback no longer matches its pad. The server's `stale` flag is the
 * truth; `padEditedAt` (when the pad was last changed in this session, ms) lets
 * the UI mark it before the next fetch.
 */
export function isFeedbackStale(item: Pick<NoteFeedback, "stale" | "created_at">, padEditedAt?: number): boolean {
  if (item.stale) return true;
  if (padEditedAt === undefined) return false;
  const checked = Date.parse(item.created_at);
  return Number.isFinite(checked) && padEditedAt > checked;
}

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** The course-page chip: "2 mistakes, 3 to check, 1 out of date" or a calm all-clear. */
export function summaryChip(s: NoteFeedbackSummary | null | undefined): {
  text: string;
  tone: "none" | "clear" | "attention";
} {
  if (!s || s.checked_pads === 0) return { text: "Notes not checked yet", tone: "none" };
  const parts: string[] = [];
  if (s.issues > 0) parts.push(`${plural(s.issues, "mistake")} in your notes`);
  if (s.warnings > 0) parts.push(`${s.warnings} to check`);
  if (s.stale > 0) parts.push(`${s.stale} out of date`);
  if (parts.length === 0) return { text: `No problems found (${s.checked_pads} ${s.checked_pads === 1 ? "note" : "notes"} checked)`, tone: "clear" };
  return { text: parts.join(", "), tone: s.issues > 0 || s.warnings > 0 ? "attention" : "none" };
}

/** Pages the checker should look at: one page, or none (= the whole document). */
export function checkScope(page: number | null): { pages: number[] | null } {
  return { pages: page === null ? null : [page] };
}

/** The checker can't read ink without vision, so it files an info finding quoting "[ink]". */
export function isInkQuote(quote: string | null | undefined): boolean {
  return (quote ?? "").trim().toLowerCase() === "[ink]";
}
