"use client";

import { errorMessage } from "@/lib/api";
import type { JobRunner } from "@/lib/useJob";
import { Button, ErrorMessage, ProgressBar } from "@/components/ui";

/** Progress, failure and retry for one background job (topics, study notes). */
export function JobProgress({
  runner,
  label,
  readOnly = false,
}: {
  runner: JobRunner;
  /** e.g. "Rebuilding topics" */
  label: string;
  readOnly?: boolean;
}) {
  const { job, error, active } = runner;

  if (error) {
    return (
      <ErrorMessage onRetry={readOnly ? undefined : () => void runner.retry()}>
        {errorMessage(error, "Couldn't start the job.")}
      </ErrorMessage>
    );
  }
  if (job?.status === "failed") {
    return (
      <div
        role="alert"
        className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-danger/30 bg-danger-soft px-4 py-3 text-sm"
      >
        <div className="min-w-0">
          <p className="font-medium text-danger">{label} failed</p>
          {job.error && <p className="mt-0.5 break-words text-fg-muted">{job.error}</p>}
          <p className="mt-0.5 text-xs text-fg-muted">
            Tried {job.attempts} of {job.max_attempts} times.
          </p>
        </div>
        {!readOnly && (
          <Button onClick={() => void runner.retry()} disabled={active}>
            Retry
          </Button>
        )}
      </div>
    );
  }
  if (!active) return null;

  const queued = !job || job.status === "queued";
  const retrying = job && job.attempts > 0 && job.status === "queued" && job.error;
  return (
    <div className="rounded-md border border-line bg-surface px-4 py-3" aria-live="polite">
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <span>
          {label}
          {queued ? " (queued)" : "…"}
        </span>
        {job && !queued && <span className="tabular-nums text-fg-muted">{Math.round(job.progress * 100)}%</span>}
      </div>
      <ProgressBar className="mt-2" label={label} value={queued ? null : job!.progress} />
      {retrying && (
        <p className="mt-2 text-xs text-warning">
          Attempt {job.attempts} failed ({job.error}); retrying automatically.
        </p>
      )}
    </div>
  );
}
