"use client";

import Link from "next/link";
import { useEffect, useMemo } from "react";
import { api, errorMessage, type NoteSection, type StudyNotes } from "@/lib/api";
import { groupByChapter } from "@/lib/chapters";
import { citationLinks, type SlideIndex } from "@/lib/citations";
import { coverageHeadline } from "@/lib/coverage";
import { useJob } from "@/lib/useJob";
import { useResource } from "@/lib/useResource";
import { Button, EmptyState, ErrorMessage, Spinner, formatDate } from "@/components/ui";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";
import { BackToChapters, ChapterFolders, useChapterParam } from "./ChapterFolders";
import { JobProgress } from "./JobProgress";
import { MathText } from "./MathText";
import { SlideChips } from "./SlideChips";

export function StudyNotesSection() {
  const ws = useWorkspace();
  const { courseId, access, decks, slideIndex, readyKey } = ws;
  const notes = useResource<StudyNotes>(`study-notes:${courseId}:${readyKey}`, (signal) =>
    api.getStudyNotes(courseId, { signal }),
  );
  const { reload } = notes;

  const runner = useJob({
    storageKey: `lemma:job:notes:${courseId}`,
    start: () => api.generateStudyNotes(courseId),
    onDone: () => {
      reload();
      ws.usage.reload();
    },
  });

  const data = notes.data;
  const generated = Boolean(data && data.coverage.generated && data.sections.length > 0);
  const base = `/courses/${encodeURIComponent(courseId)}`;
  const chapterParam = useChapterParam();
  const chapters = useMemo(
    () => groupByChapter(decks, data?.sections ?? [], sectionSlideIds, slideIndex),
    [decks, data, slideIndex],
  );
  const open = chapterParam === null ? null : (chapters.find((c) => c.documentId === chapterParam) ?? null);

  // Links like ?chapter=X#topic-Y arrive before the notes load: scroll once they render.
  const ready = Boolean(open && generated);
  useEffect(() => {
    if (!ready || !window.location.hash) return;
    document.getElementById(decodeURIComponent(window.location.hash.slice(1)))?.scrollIntoView({ block: "start" });
  }, [ready]);

  const generateButton = !access.readOnly && (
    <Button
      variant={generated ? "ghost" : "primary"}
      className={generated ? "text-accent!" : ""}
      onClick={() => void runner.start()}
      disabled={runner.active || (decks.length === 0 && !ws.slidesLoading)}
    >
      {runner.active ? "Writing notes…" : generated ? "Regenerate notes" : "Generate study notes"}
    </Button>
  );

  return (
    <div className="space-y-6">
      {open ? (
        <div className="space-y-2">
          <BackToChapters />
          <SectionHeader
            title={open.name}
            description="Study notes for this chapter. Click a slide number to see where a point comes from."
          />
        </div>
      ) : (
        <SectionHeader
          title="Study notes"
          description="Short revision notes for every topic, chapter by chapter. Each point links to the slide it comes from."
          actions={!generated && generateButton}
        />
      )}

      <JobProgress runner={runner} label="Writing study notes" readOnly={access.readOnly} />

      {notes.error && !data ? (
        <ErrorMessage onRetry={reload}>{errorMessage(notes.error, "Couldn't load the study notes.")}</ErrorMessage>
      ) : !data ? (
        <Spinner label="Loading study notes" />
      ) : !generated ? (
        <EmptyState title="No study notes yet">
          {decks.length === 0 ? (
            <>
              <Link href={base} className="text-accent underline underline-offset-2">
                Add your lecture slides
              </Link>{" "}
              first: the notes are written from them.
            </>
          ) : access.readOnly ? (
            "Notes haven't been written for this course."
          ) : (
            "Press “Generate study notes” and Lemma will write them from your slides. It takes about a minute per file."
          )}
        </EmptyState>
      ) : open ? (
        <>
          {open.items.length > 3 && <Contents sections={open.items} />}
          {open.items.length === 0 ? (
            <EmptyState title="No notes for this chapter">Try “Regenerate notes” on the Study notes page.</EmptyState>
          ) : (
            <div className="space-y-8">
              {open.items.map((sec) => (
                <NoteSectionView key={sec.id} section={sec} index={slideIndex} />
              ))}
            </div>
          )}
        </>
      ) : (
        <>
          <CoverageSummary notes={data} href={`${base}/coverage`} />
          {chapterParam !== null && (
            <p className="text-sm text-fg-muted">That chapter isn&apos;t in this course any more. Pick one below.</p>
          )}
          <ChapterFolders
            label="Chapters"
            noun={["topic", "topics"]}
            chapters={chapters.map((c) => ({ ...c, count: c.items.length }))}
          />
          <p className="flex flex-wrap items-center gap-2 border-t border-line pt-4 text-sm text-fg-muted">
            {data.generated_at && <>Written {formatDate(data.generated_at)}.</>}
            {generateButton && <> Added new slides? {generateButton}</>}
          </p>
        </>
      )}
    </div>
  );
}

/** Every slide a note section touches: its cited slides and the ones it skipped. */
function sectionSlideIds(sec: NoteSection): string[] {
  return [...sec.points.flatMap((p) => p.slide_ids), ...sec.skipped.map((s) => s.slide_id)];
}

function CoverageSummary({ notes, href }: { notes: StudyNotes; href: string }) {
  const c = notes.coverage;
  const headline = coverageHeadline(c);
  const gaps = c.missing.length;
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line bg-surface px-4 py-3 text-sm">
      <p>
        {gaps === 0 ? (
          <>
            <span aria-hidden className="text-success">✓ </span>
            <span className="font-medium">Nothing left out.</span>{" "}
            <span className="text-fg-muted">{headline.text}.</span>
          </>
        ) : (
          <>
            <span aria-hidden className="text-danger">! </span>
            <span className="font-medium">
              {gaps} {gaps === 1 ? "slide isn't" : "slides aren't"} in the notes yet.
            </span>{" "}
            <span className="text-fg-muted">{headline.text}.</span>
          </>
        )}
      </p>
      <Link href={href} className="text-accent underline-offset-2 hover:underline">
        Check every slide
      </Link>
    </div>
  );
}

const anchorId = (sec: NoteSection) => (sec.topic_id ? `topic-${sec.topic_id}` : `notes-${sec.id}`);

function Contents({ sections }: { sections: NoteSection[] }) {
  return (
    <nav aria-label="Topics in this chapter" className="text-sm">
      <ol className="flex flex-wrap gap-x-4 gap-y-1 text-fg-muted">
        {sections.map((s, i) => (
          <li key={s.id}>
            <a href={`#${anchorId(s)}`} className="hover:text-fg hover:underline">
              <span className="tabular-nums">{i + 1}.</span> {s.heading}
            </a>
          </li>
        ))}
      </ol>
    </nav>
  );
}

function NoteSectionView({ section, index }: { section: NoteSection; index: SlideIndex }) {
  const headingId = `${anchorId(section)}-heading`;
  return (
    <section id={anchorId(section)} aria-labelledby={headingId} className="scroll-mt-6" data-section={section.id}>
      <h3 id={headingId} className="border-b border-line pb-1.5 font-semibold tracking-tight">
        {section.heading}
        {section.topic_id === null && (
          <span className="ml-2 text-xs font-normal text-fg-muted">(slides that fit no topic)</span>
        )}
      </h3>
      {section.points.length === 0 ? (
        <p className="mt-2 text-sm text-fg-muted">No points in this section.</p>
      ) : (
        <ul className="mt-3 space-y-2.5">
          {section.points.map((p, i) => {
            const links = citationLinks(p.slide_ids, index);
            const first = links[0];
            return (
              <li key={i} className="flex gap-2.5 leading-relaxed">
                <span aria-hidden className="mt-[0.6em] h-1 w-1 shrink-0 rounded-full bg-fg-muted" />
                <div className="min-w-0">
                  {first ? (
                    <Link
                      href={first.href}
                      className="text-fg underline-offset-2 hover:text-accent hover:underline"
                    >
                      <MathText text={p.text} />
                    </Link>
                  ) : (
                    <MathText text={p.text} />
                  )}{" "}
                  <SlideChips links={links} label="Cited slides" className="ml-0.5" />
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {section.skipped.length > 0 && (
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer text-fg-muted hover:text-fg">
            {section.skipped.length} {section.skipped.length === 1 ? "slide" : "slides"} left out on purpose, and why
          </summary>
          <ul className="mt-2 space-y-1.5">
            {section.skipped.map((s) => {
              const links = citationLinks([s.slide_id], index);
              return (
                <li key={s.slide_id} className="flex flex-wrap items-baseline gap-2">
                  {links.length > 0 ? (
                    <SlideChips links={links} label="Skipped slide" />
                  ) : (
                    <span className="text-fg-muted">Unknown slide</span>
                  )}
                  <span className="text-fg-muted">{s.reason}</span>
                </li>
              );
            })}
          </ul>
        </details>
      )}
    </section>
  );
}
