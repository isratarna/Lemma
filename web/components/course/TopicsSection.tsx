"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { api, errorMessage, type Topic } from "@/lib/api";
import { groupByChapter, slidesInChapter } from "@/lib/chapters";
import { citationLinks, type SlideIndex } from "@/lib/citations";
import { useJob } from "@/lib/useJob";
import { useResource } from "@/lib/useResource";
import { Button, EmptyState, ErrorMessage, Spinner } from "@/components/ui";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";
import { BackToChapters, ChapterFolders, useChapterParam } from "./ChapterFolders";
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
  const chapterParam = useChapterParam();
  const chapters = useMemo(
    () => groupByChapter(decks, topics.data ?? [], (t) => t.slide_ids, slideIndex),
    [decks, topics.data, slideIndex],
  );
  const open = chapterParam === null ? null : (chapters.find((c) => c.documentId === chapterParam) ?? null);
  const base = `/courses/${encodeURIComponent(courseId)}`;

  return (
    <div className="space-y-6">
      {open ? (
        <div className="space-y-2">
          <BackToChapters />
          <SectionHeader
            title={open.name}
            description={`${open.items.length} ${open.items.length === 1 ? "topic" : "topics"} in this chapter. Click a slide number to open that slide.`}
            actions={
              open.documentId && (
                <Link
                  href={`/documents/${encodeURIComponent(open.documentId)}`}
                  className="inline-flex items-center rounded-md border border-line bg-surface px-3 py-1.5 text-sm font-medium hover:border-line-strong hover:bg-surface-muted"
                >
                  Open the slides
                </Link>
              )
            }
          />
        </div>
      ) : (
        <SectionHeader
          title="Topics"
          description="Your course, chapter by chapter. Each file of lecture slides is a chapter: open one to see the topics it covers."
        />
      )}

      <JobProgress runner={runner} label="Rebuilding topics" readOnly={access.readOnly} />

      {topics.error && !topics.data ? (
        <ErrorMessage onRetry={reload}>{errorMessage(topics.error, "Couldn't load topics.")}</ErrorMessage>
      ) : !topics.data ? (
        <Spinner label="Loading topics" />
      ) : topics.data.length === 0 ? (
        <EmptyState title="No topics yet">
          {decks.length === 0 ? (
            processing ? (
              "Your slides are still being read. Topics appear here when they're ready."
            ) : (
              <>
                <Link href={base} className="text-accent underline underline-offset-2">
                  Add your lecture slides
                </Link>{" "}
                and Lemma will split them into topics.
              </>
            )
          ) : waiting ? (
            "Finding the topics in your slides…"
          ) : access.readOnly ? (
            "This course has no topics."
          ) : (
            "Choose “Rebuild topics” below to find them."
          )}
        </EmptyState>
      ) : open ? (
        <>
          {open.items.length === 0 ? (
            <EmptyState title="No topics in this chapter">
              Try “Rebuild topics” below if you added these slides recently.
            </EmptyState>
          ) : (
            <ol className="space-y-3" aria-label={`Topics in ${open.name}`}>
              {open.items.map((t, i) => (
                <TopicCard
                  key={t.id}
                  topic={t}
                  number={i + 1}
                  slideIds={open.documentId ? slidesInChapter(t.slide_ids, slideIndex, open.documentId) : t.slide_ids}
                  slideIndex={slideIndex}
                  notesHref={`${base}/notes?chapter=${encodeURIComponent(open.documentId)}#topic-${t.id}`}
                  quizHref={`${base}/practice?topics=${encodeURIComponent(t.id)}`}
                />
              ))}
            </ol>
          )}
          {hasBackfill && (
            <p className="text-xs text-fg-muted">
              <span aria-hidden className="mr-1 inline-block rounded border border-dashed border-line-strong px-1">
                N*
              </span>
              A dashed slide number with * was put in a topic because of where it sits in the slides, not because of
              what it says.
            </p>
          )}
        </>
      ) : (
        <>
          {chapterParam !== null && (
            <p className="text-sm text-fg-muted">That chapter isn&apos;t in this course any more. Pick one below.</p>
          )}
          <ChapterFolders
            label="Chapters"
            noun={["topic", "topics"]}
            chapters={chapters.map((c) => ({ ...c, count: c.items.length }))}
          />
        </>
      )}

      {!access.readOnly && topics.data && (topics.data.length > 0 || (decks.length > 0 && !waiting)) && (
        <p className="flex flex-wrap items-center gap-2 border-t border-line pt-4 text-sm text-fg-muted">
          {topics.data.length > 0 ? "Topics look wrong, or you added new slides?" : "No topics found yet?"}
          <Button
            variant={topics.data.length > 0 ? "ghost" : "primary"}
            className={topics.data.length > 0 ? "text-accent!" : ""}
            onClick={() => void runner.start()}
            disabled={!canRebuild || runner.active}
          >
            {runner.active ? "Rebuilding…" : "Rebuild topics"}
          </Button>
        </p>
      )}
    </div>
  );
}

function TopicCard({
  topic,
  number,
  slideIds,
  slideIndex,
  notesHref,
  quizHref,
}: {
  topic: Topic;
  number: number;
  slideIds: string[];
  slideIndex: SlideIndex;
  notesHref: string;
  quizHref: string;
}) {
  const links = citationLinks(slideIds, slideIndex);
  const backfilled = new Set(topic.backfilled_slide_ids ?? []);
  return (
    <li className="rounded-lg border border-line bg-surface px-4 py-3" data-topic={topic.id}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 className="font-medium">
          <span className="mr-2 tabular-nums text-fg-muted">{number}.</span>
          {topic.name}
        </h3>
        <span className="text-xs tabular-nums text-fg-muted">
          {links.length} {links.length === 1 ? "slide" : "slides"}
        </span>
      </div>
      {topic.description && <p className="mt-1 text-sm text-fg-muted">{topic.description}</p>}
      <SlideChips links={links} backfilled={backfilled} label={`Slides in ${topic.name}`} className="mt-2" />
      <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-sm">
        <Link href={notesHref} className="text-accent hover:underline">
          Read the notes
        </Link>
        <Link href={quizHref} className="text-accent hover:underline">
          Quiz me on this
        </Link>
      </div>
    </li>
  );
}
