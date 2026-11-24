"use client";

import { useState } from "react";
import type { NoteFeedback, Side } from "@/lib/api";
import { citationLinks, type SlideIndex } from "@/lib/citations";
import { SEVERITY_LABEL, SEVERITY_MARK, isFeedbackStale, isInkQuote } from "@/lib/feedback";
import { SlideChips } from "@/components/course/SlideChips";

/** Items shown before "Show more". */
const VISIBLE = 3;

const SEVERITY_STYLE: Record<NoteFeedback["severity"], string> = {
  error: "bg-danger-soft text-danger",
  warning: "bg-warning-soft text-warning",
  info: "bg-accent-soft text-accent",
};

/**
 * The note checker's feedback for one pad.
 *
 * It sits beside the pad, never inside it: a different surface (dashed outline,
 * muted background, its own heading) and no access to the notes. It only reads
 * feedback and can dismiss it. Nothing here edits, inserts into or saves a pad.
 */
export function FeedbackPanel({
  page,
  side,
  items,
  slideIndex,
  canDismiss,
  onDismiss,
}: {
  page: number;
  side: Side;
  items: NoteFeedback[];
  slideIndex: SlideIndex;
  canDismiss: boolean;
  onDismiss: (id: string, dismissed: boolean) => void;
}) {
  const [all, setAll] = useState(false);
  if (items.length === 0) return null;
  const shown = all ? items : items.slice(0, VISIBLE);
  return (
    <aside
      data-feedback-panel
      data-page={page}
      data-side={side}
      aria-label={`Note checker feedback on the ${side} margin of page ${page}. This is not part of your notes.`}
      className="mt-2 rounded-md border border-dashed border-line-strong bg-surface-muted/70 p-2 text-xs"
    >
      <p className="mb-1.5 flex flex-wrap items-center justify-between gap-x-2 text-[11px] font-semibold tracking-wide text-fg-muted uppercase">
        <span>Checker</span>
        <span className="font-normal tracking-normal normal-case">not part of your notes</span>
      </p>
      <ul className="space-y-2">
        {shown.map((f) => (
          <FeedbackItem key={f.id} item={f} slideIndex={slideIndex} canDismiss={canDismiss} onDismiss={onDismiss} />
        ))}
      </ul>
      {items.length > VISIBLE && (
        <button
          type="button"
          onClick={() => setAll((v) => !v)}
          aria-expanded={all}
          className="mt-2 text-accent underline underline-offset-2"
        >
          {all ? "Show fewer" : `Show ${items.length - VISIBLE} more`}
        </button>
      )}
    </aside>
  );
}

function FeedbackItem({
  item: f,
  slideIndex,
  canDismiss,
  onDismiss,
}: {
  item: NoteFeedback;
  slideIndex: SlideIndex;
  canDismiss: boolean;
  onDismiss: (id: string, dismissed: boolean) => void;
}) {
  const links = citationLinks(f.slide_ids, slideIndex);
  const stale = isFeedbackStale(f);
  const ok = f.status === "ok";
  const uncertain = f.status === "uncertain";

  return (
    <li
      data-feedback={f.id}
      data-status={f.status}
      data-severity={f.severity}
      data-stale={stale ? "true" : undefined}
      className={`rounded border border-line bg-surface p-2 ${stale || f.dismissed ? "opacity-75" : ""}`}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        {ok ? (
          <span className="rounded-full bg-surface-muted px-1.5 py-px text-success">
            <span aria-hidden>✓ </span>Matches the slides
          </span>
        ) : (
          <span className={`rounded-full px-1.5 py-px ${SEVERITY_STYLE[f.severity]}`}>
            <span aria-hidden>{SEVERITY_MARK[f.severity]} </span>
            {SEVERITY_LABEL[f.severity]}
          </span>
        )}
        {uncertain && (
          <span className="rounded-full border border-dashed border-line-strong px-1.5 py-px text-fg-muted" title="The checker isn't sure">
            Not sure
          </span>
        )}
        {stale && (
          <span
            className="rounded-full border border-warning/40 bg-warning-soft px-1.5 py-px text-warning"
            title="You changed this pad after it was checked, so this may no longer apply"
          >
            Out of date
          </span>
        )}
        {f.dismissed && <span className="rounded-full bg-surface-muted px-1.5 py-px text-fg-muted">Dismissed</span>}
      </div>

      {isInkQuote(f.quote) ? (
        <p className="mt-1.5 text-fg-muted">
          <span className="rounded border border-dashed border-line-strong px-1 py-px">Handwriting</span>
        </p>
      ) : f.quote ? (
        <blockquote className="mt-1.5 border-l-2 border-line-strong pl-2 break-words text-fg-muted italic">
          <span className="sr-only">You wrote: </span>“{f.quote}”
        </blockquote>
      ) : null}
      <p className="mt-1.5 break-words text-fg">{f.message}</p>
      {f.suggestion && (
        <p className="mt-1 break-words text-fg">
          <span className="font-medium">Suggestion: </span>
          {f.suggestion}
        </p>
      )}
      {links.length > 0 && (
        <p className="mt-1.5 flex flex-wrap items-center gap-1">
          <span className="text-fg-muted">Slides:</span>
          <SlideChips links={links} label="Slides the checker compared against" />
        </p>
      )}
      {canDismiss && (
        <div className="mt-1.5 text-right">
          <button
            type="button"
            onClick={() => onDismiss(f.id, !f.dismissed)}
            className="rounded px-1.5 py-0.5 text-fg-muted underline underline-offset-2 hover:text-fg"
          >
            {f.dismissed ? "Restore" : "Dismiss"}
            <span className="sr-only"> this feedback</span>
          </button>
        </div>
      )}
    </li>
  );
}
