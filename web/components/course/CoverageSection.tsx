"use client";

import Link from "next/link";
import { useMemo } from "react";
import { api, errorMessage, type Coverage, type CoverageSlide, type Topic } from "@/lib/api";
import { slideHref } from "@/lib/citations";
import {
  STATUS_HINTS,
  STATUS_LABELS,
  STATUS_ORDER,
  backfilledSlideIds,
  coverageBuckets,
  coverageDecks,
  coverageHeadline,
  statusCounts,
  type BucketKey,
  type CellStatus,
  type CoverageCell,
} from "@/lib/coverage";
import { useResource } from "@/lib/useResource";
import { Button, EmptyState, ErrorMessage, Spinner } from "@/components/ui";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";

/** Shape, symbol and colour per status, so the grid never relies on colour alone. */
const CELL_STYLE: Record<CellStatus, { symbol: string; className: string }> = {
  cited: { symbol: "✓", className: "border-accent/50 bg-accent-soft text-fg" },
  backfilled: { symbol: "*", className: "border-dashed border-accent/60 bg-accent-soft/60 text-fg" },
  skipped: { symbol: "–", className: "coverage-hatch border-line-strong text-fg" },
  no_text: { symbol: "∅", className: "border-dotted border-line-strong bg-surface-muted text-fg-muted" },
  missing: { symbol: "!", className: "border-2 border-danger bg-danger-soft text-danger" },
};

export function CoverageSection() {
  const { courseId, decks, readyKey, slidesLoading } = useWorkspace();
  const coverage = useResource<Coverage>(`coverage:${courseId}:${readyKey}`, (signal) =>
    api.getCoverage(courseId, { signal }),
  );
  const topics = useResource<Topic[]>(`topics:${courseId}:${readyKey}`, (signal) =>
    api.listTopics(courseId, { signal }),
  );
  const backfilled = useMemo(() => backfilledSlideIds(topics.data ?? []), [topics.data]);
  const grid = useMemo(
    () => (coverage.data ? coverageDecks(coverage.data, decks, backfilled) : []),
    [coverage.data, decks, backfilled],
  );
  const counts = useMemo(() => statusCounts(grid), [grid]);
  // Name the deck next to each gap when the course has more than one.
  const deckNames = useMemo(
    () => (decks.length > 1 ? new Map(decks.map((d) => [d.document.id, d.document.filename])) : null),
    [decks],
  );
  const base = `/courses/${encodeURIComponent(courseId)}`;
  const c = coverage.data;

  return (
    <div className="space-y-6">
      <Link href={`${base}/notes`} className="inline-flex items-center gap-1 text-sm text-fg-muted hover:text-fg">
        <span aria-hidden>←</span> Study notes
      </Link>
      <SectionHeader
        title="Check every slide"
        description="Did the study notes leave anything out? Every slide is shown below: each one should be in the notes, or have a reason for being left out. Click a slide to open it."
        actions={
          <Button
            onClick={() => {
              coverage.reload();
              topics.reload();
            }}
            disabled={coverage.loading}
          >
            Refresh
          </Button>
        }
      />

      {coverage.error && !c ? (
        <ErrorMessage onRetry={coverage.reload}>{errorMessage(coverage.error, "Couldn't load coverage.")}</ErrorMessage>
      ) : !c ? (
        <Spinner label="Loading coverage" />
      ) : c.total_slides === 0 ? (
        <EmptyState title="No slides yet">
          <Link href={base} className="text-accent underline underline-offset-2">
            Upload lecture slides
          </Link>{" "}
          to check them.
        </EmptyState>
      ) : (
        <>
          <Headline coverage={c} notesHref={`${base}/notes`} />

          <section aria-labelledby="coverage-legend" className="rounded-lg border border-line bg-surface p-4">
            <h3 id="coverage-legend" className="text-sm font-medium">
              What the boxes mean
            </h3>
            <ul className="mt-2 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
              {STATUS_ORDER.map((s) => (
                <li key={s} className="flex items-start gap-2">
                  <Swatch status={s} />
                  <span>
                    <span className="font-medium">{STATUS_LABELS[s]}</span>{" "}
                    <span className="tabular-nums text-fg-muted">({counts[s]})</span>
                    <span className="block text-xs text-fg-muted">{STATUS_HINTS[s]}</span>
                  </span>
                </li>
              ))}
            </ul>
          </section>

          {slidesLoading && grid.length === 0 ? (
            <Spinner label="Loading slides" />
          ) : (
            grid.map((deck) => (
              <section key={deck.documentId} aria-labelledby={`cov-${deck.documentId}`}>
                <h3 id={`cov-${deck.documentId}`} className="flex flex-wrap items-baseline gap-x-2 text-sm font-medium">
                  <span className="min-w-0 truncate">{deck.filename}</span>
                  <span className="font-normal text-fg-muted">
                    {deck.cells.length} {deck.cells.length === 1 ? "slide" : "slides"}
                  </span>
                </h3>
                <ul
                  aria-label={`Slides in ${deck.filename}, by coverage status`}
                  className="mt-2 grid grid-cols-[repeat(auto-fill,minmax(2.75rem,1fr))] gap-1.5"
                >
                  {deck.cells.map((cell) => (
                    <li key={cell.slideId}>
                      <Cell cell={cell} />
                    </li>
                  ))}
                </ul>
              </section>
            ))
          )}

          <GapList
            title="Left out on purpose"
            empty="No slides were left out."
            slides={c.skipped}
            deckNames={deckNames}
            showReason
          />
          <GapList
            title="Missed slides"
            empty={c.generated ? "None: every slide with text is in the notes or has a reason." : "Write the study notes first, then check them here."}
            slides={c.generated ? c.missing : []}
            deckNames={deckNames}
            tone="danger"
          />
          {c.no_text.length > 0 && (
            <GapList title="Slides with no text" empty="" slides={c.no_text} deckNames={deckNames} showReason />
          )}
        </>
      )}
    </div>
  );
}

const BUCKET_BAR_CLASS: Record<BucketKey, string> = {
  cited: "bg-accent",
  skipped: "coverage-hatch border-x border-line-strong",
  no_text: "bg-line",
  missing: "bg-danger",
};

const BUCKET_DOT_CLASS: Record<BucketKey, string> = {
  cited: "bg-accent",
  skipped: "coverage-hatch border border-line-strong",
  no_text: "bg-line-strong",
  missing: "bg-danger",
};

function Headline({ coverage, notesHref }: { coverage: Coverage; notesHref: string }) {
  const h = coverageHeadline(coverage);
  const buckets = coverageBuckets(coverage);
  return (
    <div className="rounded-lg border border-line bg-surface p-4">
      <p className="text-2xl font-semibold tracking-tight tabular-nums" data-testid="coverage-headline">
        {h.text}
      </p>
      <div
        role="img"
        aria-label={buckets.map((b) => `${b.label} ${b.count}`).join(", ")}
        data-testid="coverage-bar"
        className="mt-3 flex h-3 w-full overflow-hidden rounded-full border border-line bg-surface-muted"
      >
        {buckets
          .filter((b) => b.count > 0)
          .map((b) => (
            <div
              key={b.key}
              data-bucket={b.key}
              style={{ width: `${Math.max(b.percent, 2)}%` }}
              className={`h-full transition-[width] duration-500 ${BUCKET_BAR_CLASS[b.key]}`}
              title={`${b.label}: ${b.count}`}
            />
          ))}
      </div>
      <ul className="mt-2.5 flex flex-wrap gap-2 text-xs" aria-label="Coverage buckets">
        {buckets.map((b) => (
          <li key={b.key}>
            <a
              href={`#${b.anchorId}`}
              className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface-muted/60 px-2.5 py-1 text-fg hover:border-accent hover:bg-accent-soft"
            >
              <span aria-hidden className={`h-2.5 w-2.5 shrink-0 rounded-full ${BUCKET_DOT_CLASS[b.key]}`} />
              <span>{b.label}</span>
              <span className="font-semibold tabular-nums">{b.count}</span>
            </a>
          </li>
        ))}
      </ul>
      <p className="mt-2.5 text-sm text-fg-muted">
        {!coverage.generated ? (
          <>
            No study notes yet.{" "}
            <Link href={notesHref} className="text-accent underline-offset-2 hover:underline">
              Write them first
            </Link>
            , then come back to check them.
          </>
        ) : coverage.complete ? (
          <>
            <span aria-hidden className="text-success">✓ </span>
            Nothing left out: every slide with text is in the notes or has a reason.
          </>
        ) : (
          <>
            <span aria-hidden className="text-danger">! </span>
            {coverage.missing.length === 1
              ? "1 slide isn't in the notes. Read it yourself to be safe."
              : `${coverage.missing.length} slides aren't in the notes. Read them yourself to be safe.`}
          </>
        )}
        {coverage.total_slides !== coverage.slides_with_text && (
          <>
            {" "}
            {coverage.total_slides - coverage.slides_with_text === 1
              ? `1 of ${coverage.total_slides} slides has no text (for example a picture), so it isn't counted.`
              : `${coverage.total_slides - coverage.slides_with_text} of ${coverage.total_slides} slides have no text (for example pictures), so they aren't counted.`}
          </>
        )}
      </p>
    </div>
  );
}

function Swatch({ status }: { status: CellStatus }) {
  const style = CELL_STYLE[status];
  return (
    <span
      aria-hidden
      className={`inline-flex h-6 w-6 shrink-0 items-center justify-center rounded border text-xs font-semibold ${style.className}`}
    >
      {style.symbol}
    </span>
  );
}

function cellLabel(cell: CoverageCell): string {
  const title = cell.title ? `: ${cell.title}` : "";
  const reason = cell.reason ? `. ${cell.reason}` : "";
  return `Slide ${cell.number}${title}. ${STATUS_LABELS[cell.status]}${reason}`;
}

function Cell({ cell }: { cell: CoverageCell }) {
  const style = CELL_STYLE[cell.status];
  const label = cellLabel(cell);
  return (
    <Link
      href={cell.href}
      aria-label={label}
      title={label}
      data-status={cell.status}
      data-slide={cell.number}
      className={`relative flex h-11 items-center justify-center rounded border text-sm tabular-nums transition-shadow hover:shadow-[0_0_0_2px_var(--accent)] ${style.className}`}
    >
      <span aria-hidden>{cell.number}</span>
      <span aria-hidden className="absolute top-0.5 right-1 text-[10px] leading-none font-semibold">
        {style.symbol}
      </span>
    </Link>
  );
}

function GapList({
  title,
  empty,
  slides,
  deckNames,
  showReason = false,
  tone,
}: {
  title: string;
  empty: string;
  slides: CoverageSlide[];
  deckNames: Map<string, string> | null;
  showReason?: boolean;
  tone?: "danger";
}) {
  const id = `gap-${title.replace(/\W+/g, "-").toLowerCase()}`;
  return (
    <section aria-labelledby={id}>
      <h3 id={id} className={`text-sm font-medium ${tone === "danger" && slides.length ? "text-danger" : ""}`}>
        {title} <span className="font-normal tabular-nums text-fg-muted">({slides.length})</span>
      </h3>
      {slides.length === 0 ? (
        <p className="mt-1 text-sm text-fg-muted">{empty}</p>
      ) : (
        <ul className="mt-2 divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface text-sm">
          {slides.map((s) => (
            <li key={s.slide_id}>
              <Link
                href={slideHref(s.document_id, s.number)}
                className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 px-3 py-2 transition-colors hover:bg-surface-muted"
              >
                <span className="shrink-0 font-medium text-accent">Slide {s.number}</span>
                {deckNames?.get(s.document_id) && (
                  <span className="text-xs text-fg-muted">{deckNames.get(s.document_id)}</span>
                )}
                {s.title && <span className="min-w-0 truncate font-medium">{s.title}</span>}
                {showReason && s.reason && (
                  <span className="basis-full text-fg-muted underline-offset-2 hover:underline sm:basis-auto">
                    {s.reason}
                  </span>
                )}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
