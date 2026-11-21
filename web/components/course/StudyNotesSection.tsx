"use client";

import Link from "next/link";
import { api, errorMessage, type NoteSection, type StudyNotes } from "@/lib/api";
import { citationLinks, type SlideIndex } from "@/lib/citations";
import { coverageHeadline } from "@/lib/coverage";
import { useJob } from "@/lib/useJob";
import { useResource } from "@/lib/useResource";
import { Button, EmptyState, ErrorMessage, Spinner, formatDate } from "@/components/ui";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";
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

  return (
    <div className="space-y-6">
      <SectionHeader
        title="Study notes"
        description="Revision notes for each topic. Every point cites the slides it comes from: click a citation to open that slide."
        actions={
          !access.readOnly && (
            <Button
              variant={generated ? "secondary" : "primary"}
              onClick={() => void runner.start()}
              disabled={runner.active || (decks.length === 0 && !ws.slidesLoading)}
            >
              {runner.active ? "Generating…" : generated ? "Regenerate notes" : "Generate study notes"}
            </Button>
          )
        }
      />

      <JobProgress runner={runner} label="Generating study notes" readOnly={access.readOnly} />

      {notes.error && !data ? (
        <ErrorMessage onRetry={reload}>{errorMessage(notes.error, "Couldn't load the study notes.")}</ErrorMessage>
      ) : !data ? (
        <Spinner label="Loading study notes" />
      ) : !generated ? (
        <EmptyState title="No study notes yet">
          {decks.length === 0 ? (
            <>
              <Link href={base} className="text-accent underline underline-offset-2">
                Upload lecture slides
              </Link>{" "}
              first; notes are written from them.
            </>
          ) : access.readOnly ? (
            "Notes haven't been generated for this course."
          ) : (
            "Generate them from your slides. It takes a minute or so per deck."
          )}
        </EmptyState>
      ) : (
        <>
          <CoverageSummary notes={data} href={`${base}/coverage`} />
          {data.sections.length > 3 && <Contents sections={data.sections} />}
          <div className="space-y-8">
            {data.sections.map((sec) => (
              <NoteSectionView key={sec.id} section={sec} index={slideIndex} />
            ))}
          </div>
          {data.generated_at && (
            <p className="text-xs text-fg-muted">Generated {formatDate(data.generated_at)}.</p>
          )}
        </>
      )}
    </div>
  );
}

function CoverageSummary({ notes, href }: { notes: StudyNotes; href: string }) {
  const c = notes.coverage;
  const headline = coverageHeadline(c);
  const gaps = c.missing.length;
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line bg-surface px-4 py-3 text-sm">
      <p>
        <span className="font-medium tabular-nums">{headline.text}</span>
        <span className="text-fg-muted">
          {" · "}
          {gaps === 0 ? (
            <>
              <span aria-hidden>✓ </span>no silent gaps
            </>
          ) : (
            `${gaps} ${gaps === 1 ? "slide" : "slides"} missing`
          )}
          {c.skipped.length > 0 && ` · ${c.skipped.length} skipped with a reason`}
        </span>
      </p>
      <Link href={href} className="text-accent underline-offset-2 hover:underline">
        See coverage
      </Link>
    </div>
  );
}

const anchorId = (sec: NoteSection) => `notes-${sec.id}`;

function Contents({ sections }: { sections: NoteSection[] }) {
  return (
    <nav aria-label="Note sections" className="text-sm">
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
          <span className="ml-2 text-xs font-normal text-fg-muted">(slides outside any topic)</span>
        )}
      </h3>
      {section.points.length === 0 ? (
        <p className="mt-2 text-sm text-fg-muted">No points in this section.</p>
      ) : (
        <ul className="mt-3 space-y-2.5">
          {section.points.map((p, i) => (
            <li key={i} className="flex gap-2.5 leading-relaxed">
              <span aria-hidden className="mt-[0.6em] h-1 w-1 shrink-0 rounded-full bg-fg-muted" />
              <div className="min-w-0">
                <MathText text={p.text} />{" "}
                <SlideChips links={citationLinks(p.slide_ids, index)} label="Cited slides" className="ml-0.5" />
              </div>
            </li>
          ))}
        </ul>
      )}
      {section.skipped.length > 0 && (
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer text-fg-muted hover:text-fg">
            {section.skipped.length} {section.skipped.length === 1 ? "slide" : "slides"} skipped, with reasons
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
