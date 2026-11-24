"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import type { PDFDocumentLoadingTask, PDFDocumentProxy } from "pdfjs-dist";
import { courseAccess } from "@/lib/access";
import {
  api,
  errorMessage,
  type Course,
  type Explanation,
  type ExplanationFormat,
  type Slide,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-state";
import { slideHref } from "@/lib/citations";
import { coverageHeadline } from "@/lib/coverage";
import { FORMAT_LABELS, FORMAT_OPTIONS, STYLE_LABELS, pairRows, saveBlob, sourcesLabel, type PairRow } from "@/lib/explain";
import { useElementWidth, useNearViewport } from "@/lib/hooks";
import { demoCourseIds, useMe } from "@/lib/me";
import { openPdf } from "@/lib/pdf";
import { useEffectiveTheme, type EffectiveTheme } from "@/lib/theme";
import { useResource } from "@/lib/useResource";
import { Badge, Button, ErrorMessage, Notice, Spinner, segmentedGroup, segmentedItem } from "@/components/ui";
import { DEFAULT_INK, type InkSettings } from "@/components/reader/ink";
import { MarginPad, PAD_HEADER_HEIGHT } from "@/components/reader/MarginPad";
import { useNotesAutosave, type NotesAutosave } from "@/components/reader/notes";
import { PAD_GAP, PAD_RATIO, type PageSize } from "@/components/reader/PageRow";
import { PdfPageCanvas } from "@/components/reader/PdfPageCanvas";
import { InkToolbar, SaveIndicator } from "@/components/reader/Toolbar";

const SIDE_PADDING = 16;
/** Below this page width, the original and the explanation stack instead of sitting side by side. */
const MIN_SIDE_BY_SIDE_PAGE = 260;
const MAX_PAGE_WIDTH = 720;

interface LoadedPdf {
  doc: PDFDocumentProxy;
  task: PDFDocumentLoadingTask;
  sizes: PageSize[];
}

function usePdf(documentId: string, key: string) {
  const pdf = useResource<LoadedPdf>(`${key}:${documentId}`, async (signal) => {
    const { task, doc } = await openPdf({
      url: api.documentFileUrl(documentId),
      httpHeaders: await api.documentFileHeaders(),
    });
    if (signal.aborted) void task.destroy();
    else signal.addEventListener("abort", () => void task.destroy());
    const d = await doc;
    const sizes: PageSize[] = [];
    for (let i = 1; i <= d.numPages; i++) {
      const vp = (await d.getPage(i)).getViewport({ scale: 1 });
      sizes.push({ width: vp.width, height: vp.height });
    }
    return { doc: d, task, sizes };
  });
  useEffect(() => {
    const task = pdf.data?.task;
    return () => void task?.destroy();
  }, [pdf.data]);
  return pdf;
}

/** A notes autosave for one document, loaded from the server once. */
function useDocNotes(documentId: string) {
  const autosave = useNotesAutosave(documentId);
  const { store } = autosave.notes;
  const load = useResource<true>(`explain-notes:${documentId}`, async (signal) => {
    store.load(await api.listNotes(documentId, { signal }));
    return true;
  });
  return { ...autosave, load };
}

export function ExplanationViewer({ id }: { id: string }) {
  const exp = useResource<Explanation>(`explanation:${id}`, (signal) => api.getExplanation(id, { signal }));
  const courseId = exp.data?.course_id;
  const course = useResource<Course>(courseId ? `course:${courseId}` : null, (signal) =>
    api.getCourse(courseId!, { signal }),
  );
  const auth = useAuth();
  const me = useMe();
  const access = courseAccess(course.data ?? (courseId ? { id: courseId } : null), auth, demoCourseIds(me));
  const data = exp.data;
  const back = courseId ? `/courses/${encodeURIComponent(courseId)}/explain` : "/";

  return (
    <div className="flex h-[calc(100dvh-3rem)] flex-col">
      {exp.error && !data ? (
        <div className="mx-auto w-full max-w-xl px-4 py-10">
          <Link href="/" className="text-sm text-fg-muted hover:text-fg">
            <span aria-hidden>←</span> Courses
          </Link>
          <div className="mt-4">
            <ErrorMessage onRetry={exp.reload}>{errorMessage(exp.error, "Couldn't load this explanation.")}</ErrorMessage>
          </div>
        </div>
      ) : !data ? (
        <div className="flex justify-center py-16">
          <Spinner label="Opening" />
        </div>
      ) : data.status !== "done" || !data.output_document_id ? (
        <div className="mx-auto w-full max-w-xl px-4 py-10">
          <Link href={back} className="text-sm text-fg-muted hover:text-fg">
            <span aria-hidden>←</span> Explanations
          </Link>
          <div className="mt-4">
            <Notice tone={data.status === "failed" ? "warning" : undefined}>
              {data.status === "failed"
                ? `This explanation couldn't be written${data.job?.error ? `: ${data.job.error}` : "."}`
                : "This explanation is still being written. Come back in a minute."}
            </Notice>
          </div>
        </div>
      ) : (
        <SideBySide
          explanation={data}
          outputId={data.output_document_id}
          back={back}
          readOnly={access.readOnly}
        />
      )}
    </div>
  );
}

function SideBySide({
  explanation,
  outputId,
  back,
  readOnly: courseReadOnly,
}: {
  explanation: Explanation;
  outputId: string;
  back: string;
  readOnly: boolean;
}) {
  const sourceId = explanation.document_id;
  const deck = useResource<Slide[]>(`slides:${sourceId}:explain`, (signal) => api.listSlides(sourceId, { signal }));
  const src = usePdf(sourceId, "pdf-src");
  const out = usePdf(outputId, "pdf-out");
  const srcNotes = useDocNotes(sourceId);
  const outNotes = useDocNotes(outputId);
  const theme = useEffectiveTheme();
  const [ink, setInk] = useState<InkSettings>(DEFAULT_INK);
  const [showCoverage, setShowCoverage] = useState(false);

  const scrollRef = useRef<HTMLDivElement>(null);
  const width = useElementWidth(scrollRef);
  const sideBySideWidth = Math.floor((width - PAD_GAP * 3) / (2 * (1 + PAD_RATIO)));
  const wide = sideBySideWidth >= MIN_SIDE_BY_SIDE_PAGE;
  const pageWidth = Math.max(
    120,
    Math.min(MAX_PAGE_WIDTH, wide ? sideBySideWidth : Math.floor((width - PAD_GAP) / (1 + PAD_RATIO))),
  );

  const rows = useMemo(() => pairRows(explanation.slides, deck.data ?? []), [explanation.slides, deck.data]);
  const perPage = useMemo(() => {
    const m = new Map<number, Slide[]>();
    for (const s of deck.data ?? []) m.set(s.page, [...(m.get(s.page) ?? []), s]);
    return m;
  }, [deck.data]);

  const readOnly = courseReadOnly || Boolean(srcNotes.load.error) || Boolean(outNotes.load.error);
  // One indicator for both documents' pads: show whichever needs attention most.
  const rank = { failed: 5, retrying: 4, saving: 3, pending: 2, saved: 1, idle: 0 } as const;
  const worst = rank[outNotes.status] > rank[srcNotes.status] ? outNotes : srcNotes;
  const name = explanation.document_filename.replace(/\.[^.]+$/, "");
  const fatal = deck.error ?? src.error ?? out.error;
  const ready = deck.data && src.data && out.data && srcNotes.load.data && outNotes.load.data && width > 0;

  return (
    <>
      <div className="border-b border-line bg-surface">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2">
          <div className="flex min-w-0 flex-1 basis-full items-center gap-3 md:basis-auto">
            <Link
              href={back}
              className="shrink-0 rounded-md px-1.5 py-0.5 text-sm text-fg-muted hover:bg-surface-muted hover:text-fg"
            >
              <span aria-hidden>←</span> Explanations
            </Link>
            <h1 className="min-w-0 truncate text-sm font-medium" title={explanation.document_filename}>
              {name}, explained
              <span className="font-normal text-fg-muted"> · {STYLE_LABELS[explanation.style]}</span>
            </h1>
          </div>
          <ViewSwitch sourceId={sourceId} outputId={outputId} />
          {!courseReadOnly && <InkToolbar value={ink} onChange={setInk} />}
          {!courseReadOnly && (
            <div className="w-full sm:w-auto sm:max-w-64">
              <SaveIndicator
                status={worst.status}
                error={worst.error}
                onRetry={() => {
                  srcNotes.notes.retryNow();
                  outNotes.notes.retryNow();
                }}
              />
            </div>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 pb-2 text-sm">
          <CoverageLine explanation={explanation} open={showCoverage} onToggle={() => setShowCoverage((v) => !v)} />
          <Downloads explanation={explanation} />
        </div>
        {showCoverage && <CoverageDetails explanation={explanation} />}
      </div>

      <div ref={scrollRef} className="relative flex-1 overflow-auto" style={{ paddingInline: SIDE_PADDING }}>
        {fatal ? (
          <div className="mx-auto max-w-xl py-10">
            <ErrorMessage
              onRetry={() => {
                deck.reload();
                src.reload();
                out.reload();
              }}
            >
              {errorMessage(fatal, "The slides couldn't be opened.")}
            </ErrorMessage>
          </div>
        ) : !ready ? (
          <div className="flex justify-center py-16">
            <Spinner label="Opening the slides" />
          </div>
        ) : rows.length === 0 ? (
          <div className="mx-auto max-w-xl py-10">
            <Notice>The AI didn&apos;t write any explanation slides for this file. Try again with another style.</Notice>
          </div>
        ) : (
          <div className="flex flex-col gap-10 py-6">
            {rows.map((row) => (
              <PairRowView
                key={row.index}
                row={row}
                wide={wide}
                pageWidth={pageWidth}
                src={src.data!}
                out={out.data!}
                perPage={perPage}
                srcNotes={srcNotes.notes}
                outNotes={outNotes.notes}
                ink={ink}
                theme={theme}
                readOnly={readOnly}
                scrollRoot={scrollRef}
                total={rows.length}
              />
            ))}
          </div>
        )}
      </div>
    </>
  );
}

function ViewSwitch({ sourceId, outputId }: { sourceId: string; outputId: string }) {
  return (
    <nav aria-label="View" className={segmentedGroup}>
      <span aria-current="page" className={segmentedItem(true)}>
        Side by side
      </span>
      <Link href={`/documents/${encodeURIComponent(outputId)}`} className={segmentedItem(false)}>
        Explanation only
      </Link>
      <Link href={`/documents/${encodeURIComponent(sourceId)}`} className={segmentedItem(false)}>
        Original only
      </Link>
    </nav>
  );
}

function CoverageLine({
  explanation,
  open,
  onToggle,
}: {
  explanation: Explanation;
  open: boolean;
  onToggle: () => void;
}) {
  const c = explanation.coverage;
  const h = coverageHeadline(c);
  const gaps = c.missing.length;
  return (
    <p className="flex flex-wrap items-center gap-x-2">
      {gaps === 0 ? (
        <>
          <span aria-hidden className="text-success">
            ✓
          </span>
          <span>
            Every slide explained{" "}
            <span className="text-fg-muted">
              · {h.cited} of {h.total} {h.total === 1 ? "slide" : "slides"} ({h.percent}%)
            </span>
          </span>
        </>
      ) : (
        <>
          <span aria-hidden className="text-danger">
            !
          </span>
          <span className="text-danger">
            {gaps} {gaps === 1 ? "slide wasn't" : "slides weren't"} explained
          </span>
        </>
      )}
      <button type="button" onClick={onToggle} aria-expanded={open} className="text-accent hover:underline">
        {open ? "Hide details" : "Details"}
      </button>
    </p>
  );
}

function CoverageDetails({ explanation }: { explanation: Explanation }) {
  const c = explanation.coverage;
  const lists: { title: string; items: typeof c.missing; tone?: "danger" }[] = [
    { title: "Not explained, no reason given", items: c.missing, tone: "danger" },
    { title: "Left out on purpose", items: c.skipped },
    { title: "No text could be read", items: c.no_text },
  ];
  return (
    <div className="space-y-3 border-t border-line px-4 py-3 text-sm">
      <p className="text-fg-muted">
        Checked in code against your {c.total_slides} slides: each one is explained by an explanation slide, left out
        with a reason, or listed here as a gap.
        {c.invalid_citations_dropped > 0 &&
          ` ${c.invalid_citations_dropped} ${
            c.invalid_citations_dropped === 1 ? "reference to a slide that doesn't" : "references to slides that don't"
          } exist ${c.invalid_citations_dropped === 1 ? "was" : "were"} thrown away.`}
      </p>
      {lists
        .filter((l) => l.items.length > 0)
        .map((l) => (
          <div key={l.title}>
            <h3 className={`font-medium ${l.tone === "danger" ? "text-danger" : ""}`}>
              {l.title} ({l.items.length})
            </h3>
            <ul className="mt-1 flex flex-wrap gap-x-4 gap-y-1">
              {l.items.map((s) => (
                <li key={s.slide_id}>
                  <Link href={slideHref(s.document_id, s.number)} className="text-accent hover:underline">
                    Slide {s.number}
                  </Link>
                  {s.title && <span className="text-fg-muted"> {s.title}</span>}
                  {s.reason && <span className="text-fg-muted"> ({s.reason})</span>}
                </li>
              ))}
            </ul>
          </div>
        ))}
    </div>
  );
}

function Downloads({ explanation }: { explanation: Explanation }) {
  const [busy, setBusy] = useState<ExplanationFormat | null>(null);
  const [error, setError] = useState<unknown>(null);
  const formats = FORMAT_OPTIONS.map((f) => f.value).filter((f) => f === "pdf" || explanation.formats.includes(f));
  const download = async (f: ExplanationFormat) => {
    setBusy(f);
    setError(null);
    try {
      const { blob, filename } = await api.downloadExplanation(explanation.id, f);
      saveBlob(blob, filename);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(null);
    }
  };
  return (
    <div className="flex flex-wrap items-center gap-2">
      {formats.map((f) => (
        <Button key={f} className="px-2.5! py-1! text-xs!" onClick={() => void download(f)} disabled={busy !== null}>
          {busy === f ? "Downloading…" : `Download ${FORMAT_LABELS[f]}`}
        </Button>
      ))}
      {error !== null && (
        <span role="alert" className="text-xs text-danger">
          {errorMessage(error, "Download failed.")}
        </span>
      )}
    </div>
  );
}

interface RowProps {
  row: PairRow;
  wide: boolean;
  pageWidth: number;
  src: LoadedPdf;
  out: LoadedPdf;
  perPage: Map<number, Slide[]>;
  srcNotes: NotesAutosave;
  outNotes: NotesAutosave;
  ink: InkSettings;
  theme: EffectiveTheme;
  readOnly: boolean;
  scrollRoot: RefObject<HTMLElement | null>;
  total: number;
}

function PairRowView(props: RowProps) {
  const { row, wide, pageWidth, src, out, perPage } = props;
  const { slide } = row;
  const cited = new Set(row.sources.map((s) => s.id));
  const columnWidth = Math.round(pageWidth * (1 + PAD_RATIO)) + PAD_GAP;

  const original = (
    <div className="flex flex-col gap-4" style={{ width: columnWidth }}>
      {row.sourcePages.length === 0 ? (
        <p className="text-sm text-fg-muted">The original slides for this explanation are no longer in the file.</p>
      ) : (
        row.sourcePages.map((page) => {
          const onPage = perPage.get(page) ?? [];
          const numbers = onPage.filter((s) => cited.has(s.id)).map((s) => s.number);
          return (
            <PageWithPad
              key={`src-${page}`}
              {...props}
              doc={src.doc}
              page={page}
              size={src.sizes[page - 1] ?? src.sizes[0]}
              notes={props.srcNotes}
              padSide="left"
              label={`Your slide ${numbers.join(", ")}`}
              outline={onPage.length > 1 ? onPage.filter((s) => cited.has(s.id)) : []}
            />
          );
        })
      )}
    </div>
  );
  const explained = (
    <div className="flex flex-col gap-4" style={{ width: columnWidth }}>
      {row.explanationPages.map((page, i) => (
        <PageWithPad
          key={`out-${page}`}
          {...props}
          doc={out.doc}
          page={page}
          size={out.sizes[page - 1] ?? out.sizes[0]}
          notes={props.outNotes}
          padSide="right"
          label={row.explanationPages.length > 1 ? `Explanation (${i + 1} of ${row.explanationPages.length})` : "Explanation"}
          outline={[]}
        />
      ))}
    </div>
  );

  return (
    <section aria-label={`${row.index + 1}. ${slide.title}`} data-row={row.index + 1} className="mx-auto w-max max-w-full">
      <header className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 className="font-semibold tracking-tight">
          <span className="tabular-nums text-fg-muted">
            {row.index + 1}/{props.total}
          </span>{" "}
          {slide.title}
        </h2>
        <span className="text-xs text-fg-muted">{slide.topic}</span>
        <span className="flex flex-wrap gap-1 text-xs">
          <span className="sr-only">{sourcesLabel(row.sources.map((s) => s.number))}: </span>
          {row.sources.map((s) => (
            <Link
              key={s.id}
              href={slideHref(s.document_id, s.number)}
              className="rounded border border-line px-1.5 tabular-nums text-fg-muted hover:border-accent hover:text-accent"
              title={s.title ?? undefined}
            >
              {s.number}
            </Link>
          ))}
        </span>
      </header>
      <div className={wide ? "flex items-start" : "flex flex-col"} style={{ gap: wide ? PAD_GAP : 24 }}>
        {original}
        {explained}
      </div>
      {slide.issues.length > 0 && (
        <div className="mt-3" style={{ maxWidth: wide ? columnWidth * 2 + PAD_GAP : columnWidth }}>
          <Notice tone="warning">
            <p className="font-medium">Double-check this explanation against your slide</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-5">
              {slide.issues.map((issue, i) => (
                <li key={i}>
                  <Badge className="mr-1.5">{issue.kind === "formula" ? "Formula" : "AI check"}</Badge>
                  {issue.detail}
                </li>
              ))}
            </ul>
          </Notice>
        </div>
      )}
    </section>
  );
}

function PageWithPad({
  doc,
  page,
  size,
  pageWidth,
  notes,
  padSide,
  label,
  outline,
  ink,
  theme,
  readOnly,
  scrollRoot,
}: RowProps & {
  doc: PDFDocumentProxy;
  page: number;
  size: PageSize;
  notes: NotesAutosave;
  padSide: "left" | "right";
  label: string;
  outline: Slide[];
}) {
  const ref = useRef<HTMLDivElement>(null);
  const near = useNearViewport(ref, scrollRoot);
  const pageHeight = Math.round((pageWidth * size.height) / size.width);
  const padWidth = Math.round(pageWidth * PAD_RATIO);

  const pad = near ? (
    <MarginPad
      page={page}
      side={padSide}
      width={padWidth}
      height={pageHeight}
      notes={notes}
      ink={ink}
      theme={theme}
      readOnly={readOnly}
    />
  ) : (
    <div style={{ width: padWidth, height: pageHeight + PAD_HEADER_HEIGHT }} />
  );
  const image = (
    <div className="flex flex-col">
      <div className="flex items-end pb-1.5 text-xs text-fg-muted" style={{ height: PAD_HEADER_HEIGHT }}>
        {label}
      </div>
      <div className="relative" style={{ width: pageWidth, height: pageHeight }}>
        {near ? (
          <PdfPageCanvas doc={doc} pageNumber={page} width={pageWidth} height={pageHeight} label={label} />
        ) : (
          <div className="rounded-sm bg-white/60 page-shadow" style={{ width: pageWidth, height: pageHeight }} />
        )}
        {outline.map((s) => {
          const [x0, y0, x1, y1] = s.bbox;
          return (
            <div
              key={s.id}
              aria-hidden
              className="pointer-events-none absolute rounded-[3px] border-2 border-accent/70"
              style={{
                left: `${x0 * 100}%`,
                top: `${y0 * 100}%`,
                width: `${(x1 - x0) * 100}%`,
                height: `${(y1 - y0) * 100}%`,
              }}
            />
          );
        })}
      </div>
    </div>
  );

  return (
    <div ref={ref} data-page={page} data-pad={padSide} className="flex items-start" style={{ gap: PAD_GAP }}>
      {padSide === "left" ? (
        <>
          {pad}
          {image}
        </>
      ) : (
        <>
          {image}
          {pad}
        </>
      )}
    </div>
  );
}
