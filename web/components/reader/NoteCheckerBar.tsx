"use client";

import type { Job } from "@/lib/api";
import type { FeedbackCounts } from "@/lib/feedback";
import type { JobRunner } from "@/lib/useJob";
import { JobProgress } from "@/components/course/JobProgress";
import { Button } from "@/components/ui";

/**
 * "Check my notes": ask the note checker to read this page's pads, or every
 * pad in the document. Results appear beside the pads, never inside them.
 */
export function NoteCheckerBar({
  currentPage,
  runner,
  counts,
  disabledReason,
  previewMode = false,
  previewBusy = false,
  onInsertSample,
  showFeedback,
  onShowFeedback,
  showDismissed,
  onShowDismissed,
  onCheck,
  error,
}: {
  currentPage: number;
  runner: JobRunner;
  counts: FeedbackCounts;
  /** Why checking is turned off (e.g. notes failed to load), or null. */
  disabledReason: string | null;
  previewMode?: boolean;
  previewBusy?: boolean;
  onInsertSample?: () => void;
  showFeedback: boolean;
  onShowFeedback: (v: boolean) => void;
  showDismissed: boolean;
  onShowDismissed: (v: boolean) => void;
  onCheck: (page: number | null) => void;
  error?: string | null;
}) {
  const off = disabledReason !== null;
  const checking = runner.active || previewBusy;
  const job: Job | null = runner.job;
  const summary: string[] = [];
  if (counts.issues > 0) summary.push(`${counts.issues} ${counts.issues === 1 ? "mistake" : "mistakes"}`);
  if (counts.warnings > 0) summary.push(`${counts.warnings} to check`);
  if (counts.uncertain > 0) summary.push(`${counts.uncertain} unsure`);
  if (counts.stale > 0) summary.push(`${counts.stale} out of date`);

  return (
    <section aria-label="Note checker" data-testid="note-checker" className="border-t border-line bg-surface-muted/50 px-4 py-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h2 className="text-xs font-semibold tracking-wide text-fg-muted uppercase">Note checker</h2>
        <Button onClick={() => onCheck(currentPage)} disabled={off || checking} title={disabledReason ?? undefined}>
          {previewBusy ? `Checking page ${currentPage}…` : `Check my notes: page ${currentPage}`}
        </Button>
        {!previewMode ? (
          <Button onClick={() => onCheck(null)} disabled={off || checking} title={disabledReason ?? undefined}>
            Check all pages
          </Button>
        ) : (
          onInsertSample && (
            <Button onClick={onInsertSample} disabled={checking}>
              Try sample mistake note
            </Button>
          )
        )}
        {counts.open + counts.dismissed > 0 && (
          <>
            <span className="text-xs text-fg-muted" role="status" aria-live="polite">
              {summary.length > 0 ? summary.join(", ") : counts.ok > 0 ? "No problems found" : ""}
            </span>
            <label className="flex items-center gap-1.5 text-xs text-fg-muted">
              <input
                type="checkbox"
                checked={showFeedback}
                onChange={(e) => onShowFeedback(e.target.checked)}
                className="h-3.5 w-3.5 accent-[var(--accent)]"
              />
              Show feedback
            </label>
            {counts.dismissed > 0 && (
              <label className="flex items-center gap-1.5 text-xs text-fg-muted">
                <input
                  type="checkbox"
                  checked={showDismissed}
                  onChange={(e) => onShowDismissed(e.target.checked)}
                  className="h-3.5 w-3.5 accent-[var(--accent)]"
                />
                Show dismissed ({counts.dismissed})
              </label>
            )}
          </>
        )}
      </div>
      {off && <p className="mt-1 text-xs text-fg-muted">{disabledReason}</p>}
      <p className="mt-1 text-xs text-fg-muted">
        {previewMode
          ? "Demo scratchpad: write or draw beside this page and click “Check my notes”. Nothing is saved to the server, and Lemma never edits your text."
          : "Write or draw in the margins beside each page, then ask Lemma to check your notes against the slides. It only adds comments: it never changes what you wrote."}
      </p>
      {error && (
        <p role="alert" className="mt-1 text-xs text-danger">
          {error}
        </p>
      )}
      {(runner.active || runner.error || job?.status === "failed") && (
        <div className="mt-2">
          <JobProgress runner={runner} label="Checking your notes" readOnly={off} />
        </div>
      )}
    </section>
  );
}
