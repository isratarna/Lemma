"use client";

import { useCallback, useMemo, useState } from "react";
import { api, errorMessage, isApiError, type NoteFeedback } from "@/lib/api";
import { buildSlideIndex, type Deck, type SlideIndex } from "@/lib/citations";
import { feedbackCounts, groupFeedback } from "@/lib/feedback";
import { useResource } from "@/lib/useResource";

/**
 * The note checker's feedback for one document, and what you can do with it.
 *
 * This is deliberately separate from the notes store: feedback is read from
 * its own endpoint, held in its own state, and the only write is dismissing.
 */
export function useNoteFeedback(documentId: string, showDismissed: boolean) {
  const res = useResource<NoteFeedback[] | null>(`feedback:${documentId}`, async (signal) => {
    try {
      return await api.listNoteFeedback(documentId, true, { signal });
    } catch (e) {
      // An API without the note checker has no such route: the reader works without it.
      if (isApiError(e) && (e.status === 404 || e.status === 405)) return null;
      throw e;
    }
  });
  const [dismissError, setDismissError] = useState<string | null>(null);
  const { mutate } = res;

  const available = res.data !== null;
  const items = useMemo(() => res.data ?? [], [res.data]);
  const groups = useMemo(() => groupFeedback(items, { includeDismissed: showDismissed }), [items, showDismissed]);
  const counts = useMemo(() => feedbackCounts(items), [items]);

  const dismiss = useCallback(
    async (id: string, dismissed: boolean) => {
      setDismissError(null);
      mutate((prev) => prev?.map((f) => (f.id === id ? { ...f, dismissed } : f)) ?? prev);
      try {
        const saved = await api.dismissNoteFeedback(id, dismissed);
        mutate((prev) => prev?.map((f) => (f.id === id ? saved : f)) ?? prev);
      } catch (e) {
        mutate((prev) => prev?.map((f) => (f.id === id ? { ...f, dismissed: !dismissed } : f)) ?? prev);
        setDismissError(errorMessage(e, "Couldn't update that feedback."));
      }
    },
    [mutate],
  );

  return {
    loading: res.loading && res.data === undefined,
    error: res.data === undefined ? res.error : undefined,
    /** False when the server has no note checker. */
    available,
    items,
    groups,
    counts,
    reload: res.reload,
    dismiss,
    dismissError,
    clearDismissError: () => setDismissError(null),
  };
}

/** A slide index across the whole course (feedback can cite slides in other decks). */
export function useCourseSlideIndex(courseId: string | undefined, enabled: boolean): SlideIndex {
  const res = useResource<Deck[]>(courseId && enabled ? `reader-decks:${courseId}` : null, async (signal) => {
    const docs = await api.listDocuments(courseId!, { signal });
    const ready = docs.filter((d) => d.kind === "slides" && d.status === "ready");
    return Promise.all(ready.map(async (d) => ({ document: d, slides: await api.listSlides(d.id, { signal }) })));
  });
  return useMemo(() => buildSlideIndex(res.data ?? []), [res.data]);
}
