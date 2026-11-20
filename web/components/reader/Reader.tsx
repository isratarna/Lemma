"use client";

import Link from "next/link";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { PDFDocumentLoadingTask, PDFDocumentProxy } from "pdfjs-dist";
import { api, isApiError, type Document } from "@/lib/api";
import { useElementWidth } from "@/lib/hooks";
import { openPdf } from "@/lib/pdf";
import { useEffectiveTheme } from "@/lib/theme";
import { useResource } from "@/lib/useResource";
import { ErrorMessage, Spinner } from "@/components/ui";
import { DEFAULT_INK, type InkSettings } from "./ink";
import { useNotesAutosave } from "./notes";
import { PAD_GAP, PAD_RATIO, PageRow, type PageSize } from "./PageRow";
import { InkToolbar, SaveIndicator, ZoomControl } from "./Toolbar";

const SIDE_PADDING = 16;
const MAX_FIT_PAGE_WIDTH = 1000;
/** Below this fitted page width, pads move into a drawer under each page. */
const MIN_WIDE_PAGE_WIDTH = 420;

interface LoadedPdf {
  doc: PDFDocumentProxy;
  task: PDFDocumentLoadingTask;
  firstPage: PageSize;
}

function errorText(e: unknown, fallback: string): string {
  if (isApiError(e)) return e.message;
  if (e && typeof e === "object" && "status" in e && (e as { status: unknown }).status === 404) {
    return "The PDF file for this document wasn't found.";
  }
  return fallback;
}

export function Reader({ id }: { id: string }) {
  const meta = useResource<Document>(`doc:${id}`, (signal) => api.getDocument(id, { signal }));
  const { notes, status, error: saveError } = useNotesAutosave(id);
  const notesLoad = useResource<true>(`notes:${id}`, async (signal) => {
    const list = await api.listNotes(id, { signal });
    notes.store.load(list);
    return true;
  });

  const pdf = useResource<LoadedPdf>(`pdf:${id}`, async (signal) => {
    const { task, doc } = await openPdf({
      url: api.documentFileUrl(id),
      httpHeaders: await api.documentFileHeaders(),
    });
    if (signal.aborted) void task.destroy();
    else signal.addEventListener("abort", () => void task.destroy());
    const d = await doc;
    const vp = (await d.getPage(1)).getViewport({ scale: 1 });
    return { doc: d, task, firstPage: { width: vp.width, height: vp.height } };
  });

  useEffect(() => {
    const task = pdf.data?.task;
    return () => void task?.destroy();
  }, [pdf.data]);

  // Exact per-page sizes, fetched in the background (page 1's size is used until then).
  const sizes = useResource<PageSize[]>(pdf.data ? `sizes:${id}` : null, async () => {
    const d = pdf.data!.doc;
    const out: PageSize[] = [];
    for (let i = 1; i <= d.numPages; i++) {
      const vp = (await d.getPage(i)).getViewport({ scale: 1 });
      out.push({ width: vp.width, height: vp.height });
    }
    return out;
  });

  const theme = useEffectiveTheme();
  const [ink, setInk] = useState<InkSettings>(DEFAULT_INK);
  const [zoom, setZoom] = useState(1);
  const [openDrawers, setOpenDrawers] = useState<Set<number>>(() => new Set());
  const [currentPage, setCurrentPage] = useState(1);

  const scrollRef = useRef<HTMLDivElement>(null);
  const containerWidth = useElementWidth(scrollRef);

  // --- layout -------------------------------------------------------------
  // contentRect width: already excludes the scroll container's side padding.
  const available = Math.max(0, containerWidth);
  const wideFit = Math.min(MAX_FIT_PAGE_WIDTH, (available - PAD_GAP * 2) / (1 + PAD_RATIO * 2));
  const layout: "wide" | "narrow" = wideFit >= MIN_WIDE_PAGE_WIDTH ? "wide" : "narrow";
  const fitWidth = layout === "wide" ? wideFit : Math.min(MAX_FIT_PAGE_WIDTH, available);
  const pageWidth = Math.max(120, Math.round(fitWidth * zoom));

  // Keep the reading position when zooming.
  const anchor = useRef<{ y: number; x: number } | null>(null);
  const changeZoom = (z: number) => {
    const el = scrollRef.current;
    if (el && el.scrollHeight > 0) {
      anchor.current = {
        y: (el.scrollTop + el.clientHeight / 2) / el.scrollHeight,
        x: el.scrollWidth > el.clientWidth ? (el.scrollLeft + el.clientWidth / 2) / el.scrollWidth : 0.5,
      };
    }
    setZoom(z);
  };
  useLayoutEffect(() => {
    const el = scrollRef.current;
    const a = anchor.current;
    if (!el || !a) return;
    anchor.current = null;
    el.scrollTop = a.y * el.scrollHeight - el.clientHeight / 2;
    el.scrollLeft = a.x * el.scrollWidth - el.clientWidth / 2;
  }, [pageWidth]);

  // Track the page in view for the "Page x of N" readout.
  const frame = useRef<number | null>(null);
  const onScroll = () => {
    if (frame.current !== null) return;
    frame.current = requestAnimationFrame(() => {
      frame.current = null;
      const el = scrollRef.current;
      if (!el) return;
      const probe = el.scrollTop + el.clientHeight * 0.35;
      const rows = el.querySelectorAll<HTMLElement>("[data-page]");
      let lo = 0;
      let hi = rows.length - 1;
      let found = 1;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        const r = rows[mid];
        if (r.offsetTop <= probe) {
          found = Number(r.dataset.page);
          lo = mid + 1;
        } else hi = mid - 1;
      }
      setCurrentPage(found);
    });
  };
  useEffect(
    () => () => {
      if (frame.current !== null) cancelAnimationFrame(frame.current);
    },
    [],
  );

  const goToPage = (n: number) => {
    const el = scrollRef.current?.querySelector<HTMLElement>(`[data-page="${n}"]`);
    el?.scrollIntoView({ block: "start" });
  };

  const toggleDrawer = useCallback((page: number) => {
    setOpenDrawers((prev) => {
      const next = new Set(prev);
      if (next.has(page)) next.delete(page);
      else next.add(page);
      return next;
    });
  }, []);

  const numPages = pdf.data?.doc.numPages ?? 0;
  const allOpen = numPages > 0 && openDrawers.size >= numPages;
  const toggleAll = () =>
    setOpenDrawers(allOpen ? new Set() : new Set(Array.from({ length: numPages }, (_, i) => i + 1)));

  // --- render ---------------------------------------------------------------
  const fatal = meta.error ?? pdf.error;
  const readOnly = Boolean(notesLoad.error);

  return (
    <div className="flex h-[calc(100dvh-3rem)] flex-col">
      <div className="border-b border-line bg-surface">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2">
          <div className="flex min-w-0 flex-1 basis-full items-center gap-3 md:basis-auto">
            {meta.data ? (
              <Link
                href={`/courses/${encodeURIComponent(meta.data.course_id)}`}
                className="shrink-0 text-sm text-fg-muted hover:text-fg"
                aria-label="Back to course"
              >
                ←
              </Link>
            ) : (
              <Link href="/" className="shrink-0 text-sm text-fg-muted hover:text-fg" aria-label="Back to courses">
                ←
              </Link>
            )}
            <h1 className="min-w-0 truncate text-sm font-medium" title={meta.data?.filename}>
              {meta.data?.filename ?? "Loading…"}
            </h1>
            {numPages > 0 && (
              <PageJump current={currentPage} total={numPages} onJump={goToPage} />
            )}
          </div>
          <InkToolbar value={ink} onChange={setInk} />
          <ZoomControl zoom={zoom} onZoom={changeZoom} />
          {layout === "narrow" && numPages > 0 && (
            <button
              type="button"
              onClick={toggleAll}
              aria-pressed={allOpen}
              className="rounded-md border border-line px-2.5 py-1 text-xs hover:border-line-strong"
            >
              {allOpen ? "Hide all notes" : "Show all notes"}
            </button>
          )}
          <div className="w-full sm:w-auto sm:max-w-64">
            <SaveIndicator status={status} error={saveError} onRetry={notes.retryNow} />
          </div>
        </div>
        {readOnly && (
          <div className="px-4 pb-2">
            <ErrorMessage onRetry={notesLoad.reload}>
              Couldn&apos;t load your margin notes ({errorText(notesLoad.error, "unknown error")}). Pads are
              read-only until they load, so nothing gets overwritten.
            </ErrorMessage>
          </div>
        )}
      </div>

      <div
        ref={scrollRef}
        onScroll={onScroll}
        className="relative flex-1 overflow-auto"
        style={{ paddingInline: SIDE_PADDING }}
      >
        {fatal ? (
          <div className="mx-auto max-w-xl py-10">
            <ErrorMessage onRetry={meta.error ? meta.reload : pdf.reload}>
              {errorText(fatal, "This PDF couldn't be opened.")}
            </ErrorMessage>
          </div>
        ) : !pdf.data || (notesLoad.loading && !notesLoad.data) || containerWidth === 0 ? (
          <div className="flex justify-center py-16">
            <Spinner label={pdf.data ? "Loading notes" : "Opening PDF"} />
          </div>
        ) : (
          <div className="flex flex-col gap-8 py-6">
            {Array.from({ length: numPages }, (_, i) => {
              const n = i + 1;
              return (
                <PageRow
                  key={n}
                  doc={pdf.data!.doc}
                  pageNumber={n}
                  pageSize={sizes.data?.[i] ?? pdf.data!.firstPage}
                  pageWidth={pageWidth}
                  layout={layout}
                  drawerOpen={openDrawers.has(n)}
                  onToggleDrawer={toggleDrawer}
                  notes={notes}
                  ink={ink}
                  theme={theme}
                  readOnly={readOnly}
                  scrollRoot={scrollRef}
                />
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

function PageJump({
  current,
  total,
  onJump,
}: {
  current: number;
  total: number;
  onJump: (n: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <form
      className="hidden shrink-0 items-center gap-1 text-xs text-fg-muted sm:flex"
      onSubmit={(e) => {
        e.preventDefault();
        const n = Number(draft);
        if (Number.isInteger(n) && n >= 1 && n <= total) onJump(n);
        setDraft(null);
      }}
    >
      <label htmlFor="page-jump" className="sr-only">
        Go to page
      </label>
      <input
        id="page-jump"
        inputMode="numeric"
        value={draft ?? String(current)}
        onChange={(e) => setDraft(e.target.value.replace(/\D/g, ""))}
        onBlur={() => setDraft(null)}
        className="w-10 rounded border border-line bg-surface px-1 py-0.5 text-center tabular-nums text-fg"
      />
      <span className="tabular-nums">of {total}</span>
    </form>
  );
}
