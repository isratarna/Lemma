"use client";

import { api, isApiError, type NoteFeedbackSummary } from "@/lib/api";
import { summaryChip } from "@/lib/feedback";
import { useResource } from "@/lib/useResource";

/**
 * The course's note-checker summary, or undefined while loading and null when
 * the server has no note checker (then no chip is shown).
 */
export function useNoteFeedbackSummary(courseId: string, key: string): NoteFeedbackSummary | null | undefined {
  const res = useResource<NoteFeedbackSummary | null>(`feedback-summary:${courseId}:${key}`, async (signal) => {
    try {
      return await api.getNoteFeedbackSummary(courseId, { signal });
    } catch (e) {
      if (isApiError(e) && (e.status === 404 || e.status === 405 || e.status === 403)) return null;
      throw e;
    }
  });
  return res.error ? null : res.data;
}

/** "2 mistakes, 3 to check, 1 out of date": what the note checker found across the course. */
export function NoteFeedbackChip({ summary }: { summary: NoteFeedbackSummary | null | undefined }) {
  if (!summary) return null;
  const chip = summaryChip(summary);
  const tone =
    chip.tone === "attention"
      ? "border-warning/40 bg-warning-soft text-warning"
      : chip.tone === "clear"
        ? "border-line bg-surface-muted text-success"
        : "border-line bg-surface-muted text-fg-muted";
  return (
    <p
      data-testid="feedback-chip"
      className={`inline-flex w-fit items-center gap-1.5 rounded-full border px-3 py-1 text-xs ${tone}`}
    >
      <span className="font-medium">Note checker</span>
      <span aria-hidden>·</span>
      <span>{chip.text}</span>
    </p>
  );
}
