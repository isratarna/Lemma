"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { api, errorMessage, type Topic } from "@/lib/api";
import { citationLinks } from "@/lib/citations";
import { useJob } from "@/lib/useJob";
import { useResource } from "@/lib/useResource";
import { Button, EmptyState, ErrorMessage, Spinner } from "@/components/ui";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";
import { JobProgress } from "./JobProgress";
import { SlideChips } from "./SlideChips";

/** While a course has ready slides but no topics yet, check again this many times. */
const EMPTY_TOPIC_CHECKS = 8;

export function TopicsSection() {
  const ws = useWorkspace();
  const { courseId, access, decks, slideIndex, readyKey } = ws;
  const topics = useResource<Topic[]>(`topics:${courseId}:${readyKey}`, (signal) =>
    api.listTopics(courseId, { signal }),
  );
  const { reload } = topics;

  const runner = useJob({
    storageKey: `lemma:job:topics:${courseId}`,
    start: () => api.rebuildTopics(courseId),
    onDone: () => {
      reload();
      ws.usage.reload();
    },
  });

  // Topics are built automatically after each deck is processed. When slides
  // are ready but no topics exist yet, look again a few times (with backoff).
  // The count restarts whenever a deck finishes processing (readyKey changes).
  const [checkState, setCheckState] = useState({ key: readyKey, n: 0 });
  const checks = checkState.key === readyKey ? checkState.n : 0;
  const empty = topics.data?.length === 0 && decks.length > 0 && !runner.active;
  const waiting = empty && checks < EMPTY_TOPIC_CHECKS;
  useEffect(() => {
    if (!waiting) return;
    const delay = Math.min(15000, 1500 * 1.6 ** checks);
    const t = window.setTimeout(() => {
      setCheckState({ key: readyKey, n: checks + 1 });
      reload();
    }, delay);
    return () => window.clearTimeout(t);
  }, [waiting, checks, readyKey, reload]);

  const processing = (ws.docs.data ?? []).some(
    (d) => d.kind === "slides" && (d.status === "uploaded" || d.status === "processing"),
  );
  const hasBackfill = useMemo(
    () => (topics.data ?? []).some((t) => (t.backfilled_slide_ids ?? []).length > 0),
    [topics.data],
  );

  const canRebuild = !access.readOnly && (decks.length > 0 || ws.slidesLoading);

  return (
    <div className="space-y-6">
      <SectionHeader
        title="Topics"
        description="The course split into topics, each with the slides it covers. Click a slide to open it in the reader."
        actions={
          !access.readOnly && (
            <Button onClick={() => void runner.start()} disabled={!canRebuild || runner.active}>
              {runner.active ? "Rebuilding…" : "Rebuild topics"}
            </Button>
          )
        }
      />

      <JobProgress runner={runner} label="Rebuilding topics" readOnly={access.readOnly} />

      {topics.error && !topics.data ? (
        <ErrorMessage onRetry={reload}>{errorMessage(topics.error, "Couldn't load topics.")}</ErrorMessage>
      ) : !topics.data ? (
        <Spinner label="Loading topics" />
      ) : topics.data.length === 0 ? (
        <EmptyState title="No topics yet">
          {decks.length === 0 ? (
            processing ? (
              "Topics are built once your slides finish processing."
            ) : (
              <>
                <Link href={`/courses/${encodeURIComponent(courseId)}`} className="text-accent underline underline-offset-2">
                  Upload lecture slides
                </Link>{" "}
                to build topics.
              </>
            )
          ) : waiting ? (
            "Building topics from your slides…"
          ) : access.readOnly ? (
            "This course has no topics."
          ) : (
            "Choose “Rebuild topics” to build them."
          )}
        </EmptyState>
      ) : (
        <>
          {hasBackfill && (
            <p className="text-xs text-fg-muted">
              <span aria-hidden className="mr-1 inline-block rounded border border-dashed border-line-strong px-1">
                N*
              </span>
              Slides marked with a dashed border and * were left out by the topic model and placed in the topic of
              the slides around them.
            </p>
          )}
          <ol className="space-y-3" aria-label="Topics">
            {topics.data.map((t, i) => {
              const links = citationLinks(t.slide_ids, slideIndex);
              const backfilled = new Set(t.backfilled_slide_ids ?? []);
              return (
                <li key={t.id} className="rounded-lg border border-line bg-surface px-4 py-3" data-topic={t.id}>
                  <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                    <h3 className="font-medium">
                      <span className="mr-2 tabular-nums text-fg-muted">{i + 1}.</span>
                      {t.name}
                    </h3>
                    <span className="text-xs tabular-nums text-fg-muted">
                      {t.slide_ids.length} {t.slide_ids.length === 1 ? "slide" : "slides"}
                      {backfilled.size > 0 && ` · ${backfilled.size} placed by position`}
                    </span>
                  </div>
                  {t.description && <p className="mt-1 text-sm text-fg-muted">{t.description}</p>}
                  <SlideChips
                    links={links}
                    backfilled={backfilled}
                    label={`Slides in ${t.name}`}
                    className="mt-2"
                  />
                </li>
              );
            })}
          </ol>
        </>
      )}
    </div>
  );
}
