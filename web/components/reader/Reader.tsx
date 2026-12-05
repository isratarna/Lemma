"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { PDFDocumentLoadingTask, PDFDocumentProxy } from "pdfjs-dist";
import { courseAccess } from "@/lib/access";
import { FORBIDDEN_MESSAGE, api, errorMessage, isApiError, type Course, type Document, type NoteFeedback, type Slide } from "@/lib/api";
import { useAuth } from "@/lib/auth-state";
import { parseSlideParam, slidesByPage } from "@/lib/citations";
import { useElementWidth } from "@/lib/hooks";
import { checkScope, feedbackCounts, groupFeedback } from "@/lib/feedback";
import { demoCourseIds, useMe } from "@/lib/me";
import { openPdf } from "@/lib/pdf";
import { findSlideByNumber, pageSlides, regionScrollTop, type PageSlides } from "@/lib/slides";
import { useEffectiveTheme } from "@/lib/theme";
import { useJob } from "@/lib/useJob";
import { useResource } from "@/lib/useResource";
import { DemoBanner } from "@/components/course/DemoBanner";
import { DemoAttribution } from "@/components/course/DemoAttribution";
import { ErrorMessage, Notice, Spinner } from "@/components/ui";
import { DEFAULT_INK, type InkSettings } from "./ink";
import { NoteCheckerBar } from "./NoteCheckerBar";
import { useNotesAutosave } from "./notes";
import { PAD_GAP, PAD_RATIO, PageRow, type PageSize } from "./PageRow";
import { InkToolbar, SaveIndicator, ZoomControl } from "./Toolbar";
import { useCourseSlideIndex, useNoteFeedback } from "./useNoteFeedback";

const SIDE_PADDING = 16;
const MAX_FIT_PAGE_WIDTH = 1000;
/** Below this fitted page width, pads move into a drawer under each page. */
const MIN_WIDE_PAGE_WIDTH = 420;

interface LoadedPdf {
  doc: PDFDocumentProxy;
  task: PDFDocumentLoadingTask;
  firstPage: PageSize;
}

/** How long a deep-linked slide stays highlighted. */
const FLASH_MS = 2800;

function errorText(e: unknown, fallback: string): string {
  if (isApiError(e)) return errorMessage(e, fallback);
  const status = e && typeof e === "object" && "status" in e ? (e as { status: unknown }).status : null;
  if (status === 404) return "The PDF file for this document wasn't found.";
  if (status === 409) return "This PowerPoint file hasn't been converted to PDF yet.";
  if (status === 401) return "Please sign in to open this document.";
  if (status === 403) return FORBIDDEN_MESSAGE;
  return fallback;
}

export function Reader({ id }: { id: string }) {
  const meta = useResource<Document>(`doc:${id}`, (signal) => api.getDocument(id, { signal }));
  const courseId = meta.data?.course_id;
  const course = useResource<Course>(courseId ? `course:${courseId}` : null, (signal) =>
    api.getCourse(courseId!, { signal }),
  );
  const auth = useAuth();
  const me = useMe();
  const access = courseAccess(course.data ?? (courseId ? { id: courseId } : null), auth, demoCourseIds(me));
  const demoPreviewMode = access.demo && access.readOnly;
  // A PPTX upload has no PDF (and page_count 0) until the server has converted it.
  const hasPdf = (meta.data?.page_count ?? 0) > 0;
  const slidesRes = useResource<Slide[]>(meta.data ? `slides:${id}:${meta.data.slide_count}` : null, (signal) =>
    api.listSlides(id, { signal }),
  );
  const byPage = useMemo(() => {
    const map = new Map<number, PageSlides>();
    for (const [page, list] of slidesByPage(slidesRes.data ?? [])) map.set(page, pageSlides(list));
    return map;
  }, [slidesRes.data]);
  const { notes, status, error: saveError } = useNotesAutosave(id, { localOnly: demoPreviewMode });
  const notesLoad = useResource<true>(`notes:${id}`, async (signal) => {
    const list = await api.listNotes(id, { signal });
    notes.store.load(list);
    return true;
  });

  // --- note checker: feedback lives apart from the notes and is never written into them ---
  const [showFeedback, setShowFeedback] = useState(true);
  const [showDismissed, setShowDismissed] = useState(false);
  const feedback = useNoteFeedback(id, showDismissed);
  const [previewItems, setPreviewItems] = useState<NoteFeedback[]>([]);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const effectiveItems = useMemo(
    () => (demoPreviewMode ? [...feedback.items, ...previewItems] : feedback.items),
    [demoPreviewMode, feedback.items, previewItems],
  );
  const effectiveGroups = useMemo(
    () => (demoPreviewMode ? groupFeedback(effectiveItems, { includeDismissed: showDismissed }) : feedback.groups),
    [demoPreviewMode, effectiveItems, showDismissed, feedback.groups],
  );
  const effectiveCounts = useMemo(
    () => (demoPreviewMode ? feedbackCounts(effectiveItems) : feedback.counts),
    [demoPreviewMode, effectiveItems, feedback.counts],
  );
  const feedbackCites = effectiveItems.some((f) => f.slide_ids.length > 0);
  const feedbackIndex = useCourseSlideIndex(courseId, feedbackCites);
  const checkScopeRef = useRef(checkScope(null));
  const { reload: reloadFeedback } = feedback;
  const checkRunner = useJob({
    storageKey: `lemma:job:notecheck:${id}`,
    start: async () => {
      // The checker reads what is saved on the server, so send pending edits first.
      await notes.flush();
      return api.checkNotes(id, checkScopeRef.current);
    },
    onDone: () => reloadFeedback(),
  });
  const runPreviewCheck = async (page: number) => {
    const left = notes.store.get(page, "left");
    const right = notes.store.get(page, "right");
    if (!left.text.trim() && left.strokes.length === 0 && !right.text.trim() && right.strokes.length === 0) {
      setPreviewError(`Write or draw a note in the left or right margin of page ${page} first.`);
      return;
    }
    setPreviewBusy(true);
    setPreviewError(null);
    try {
      const next = await api.previewNoteCheck(id, {
        page,
        left_text: left.text,
        right_text: right.text,
        left_strokes: left.strokes,
        right_strokes: right.strokes,
      });
      setPreviewItems((prev) => [...prev.filter((item) => item.page !== page), ...next]);
    } catch (e) {
      setPreviewError(errorMessage(e, "Couldn't check this demo note right now."));
    } finally {
      setPreviewBusy(false);
    }
  };
  const runCheck = (page: number | null) => {
    if (demoPreviewMode) {
      if (page !== null) void runPreviewCheck(page);
      return;
    }
    checkScopeRef.current = checkScope(page);
    void checkRunner.start();
  };
  const dismissFeedbackItem = (itemId: string, dismissed: boolean) => {
    if (demoPreviewMode && previewItems.some((f) => f.id === itemId)) {
      setPreviewItems((prev) => prev.map((f) => (f.id === itemId ? { ...f, dismissed } : f)));
      return;
    }
    void feedback.dismiss(itemId, dismissed);
  };
  // After the pads are edited and saved, ask again which feedback is out of date.
  const feedbackCount = useRef(0);
  useEffect(() => {
    feedbackCount.current = feedback.items.length;
  });
  useEffect(() => {
    if (demoPreviewMode || status !== "saved" || feedbackCount.current === 0) return;
    const t = window.setTimeout(reloadFeedback, 1200);
    return () => window.clearTimeout(t);
  }, [demoPreviewMode, status, reloadFeedback]);

  const pdf = useResource<LoadedPdf>(hasPdf ? `pdf:${id}` : null, async (signal) => {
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

  // Follow a PPTX conversion until there is a PDF to open.
  const converting = Boolean(meta.data && !hasPdf && meta.data.status !== "failed");
  const { reload: reloadMeta } = meta;
  useEffect(() => {
    if (!converting) return;
    const t = window.setInterval(reloadMeta, 3000);
    return () => window.clearInterval(t);
  }, [converting, reloadMeta]);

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

  // --- deep links: ?slide=N scrolls to the slide and highlights it ----------
  const searchParams = useSearchParams();
  const targetSlide = parseSlideParam(searchParams.get("slide"));
  const [flash, setFlash] = useState<{ number: number; page: number; token: number } | null>(null);
  const [missingSlide, setMissingSlide] = useState<number | null>(null);
  const handled = useRef<string | null>(null);
  const layoutReady = Boolean(
    pdf.data && sizes.data && (notesLoad.data || notesLoad.error) && containerWidth > 0,
  );
  useEffect(() => {
    if (targetSlide === null || !layoutReady || !slidesRes.data) return;
    const key = `${targetSlide}:${searchParams.toString()}`;
    if (handled.current === key) return;
    const slide = findSlideByNumber(slidesRes.data, targetSlide);
    // Wait a frame so the rows have their final sizes.
    const raf = requestAnimationFrame(() => {
      handled.current = key;
      const root = scrollRef.current;
      if (!slide) {
        setMissingSlide(targetSlide);
        return;
      }
      setMissingSlide(null);
      const image = root?.querySelector<HTMLElement>(`[data-page="${slide.page}"] [data-page-image]`);
      if (root && image) {
        const pageTop = image.getBoundingClientRect().top - root.getBoundingClientRect().top + root.scrollTop;
        root.scrollTo({
          top: regionScrollTop({
            pageTop,
            pageHeight: image.offsetHeight,
            bbox: slide.bbox,
            viewportHeight: root.clientHeight,
          }),
        });
      }
      setFlash({ number: slide.number, page: slide.page, token: Date.now() });
    });
    return () => cancelAnimationFrame(raf);
  }, [targetSlide, layoutReady, slidesRes.data, searchParams]);
  useEffect(() => {
    if (!flash) return;
    const t = window.setTimeout(() => setFlash(null), FLASH_MS);
    return () => window.clearTimeout(t);
  }, [flash]);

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
  const readOnly = Boolean(notesLoad.error) || (access.readOnly && !demoPreviewMode);
  const checkDisabledReason = !feedback.available
    ? "The note checker isn't available on this server."
    : access.readOnly && !demoPreviewMode
      ? "Sign in to check your notes."
      : notesLoad.error
        ? "Your notes didn't load, so they can't be checked yet."
        : null;

  const insertSampleDemoNote = () => {
    const sample = "Disjoint events A and B are always independent because they cannot occur together.";
    const prev = notes.store.get(currentPage, "left");
    notes.update(currentPage, "left", { text: sample, strokes: prev.strokes });
    setPreviewError(null);
    if (layout === "narrow") {
      setOpenDrawers((d) => new Set(d).add(currentPage));
    }
  };

  return (
    <div className="flex h-[calc(100dvh-3rem)] flex-col">
      <div className="border-b border-line bg-surface">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2">
          <div className="flex min-w-0 flex-1 basis-full items-center gap-3 md:basis-auto">
            {meta.data ? (
              <Link
                href={`/courses/${encodeURIComponent(meta.data.course_id)}${meta.data.kind === "explanation" ? "/explain" : ""}`}
                className="shrink-0 rounded-md px-1.5 py-0.5 text-sm text-fg-muted hover:bg-surface-muted hover:text-fg"
              >
                <span aria-hidden>←</span> {meta.data.kind === "explanation" ? "Explanations" : "Files"}
              </Link>
            ) : (
              <Link href="/" className="shrink-0 rounded-md px-1.5 py-0.5 text-sm text-fg-muted hover:bg-surface-muted hover:text-fg">
                <span aria-hidden>←</span> Courses
              </Link>
            )}
            <h1 className="min-w-0 truncate text-sm font-medium" title={meta.data?.filename}>
              {meta.data?.filename ?? "Loading…"}
            </h1>
            {numPages > 0 && (
              <PageJump current={currentPage} total={numPages} onJump={goToPage} />
            )}
          </div>
          {!readOnly && <InkToolbar value={ink} onChange={setInk} />}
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
          {!access.readOnly && (
            <div className="w-full sm:w-auto sm:max-w-64">
              <SaveIndicator status={status} error={saveError} onRetry={notes.retryNow} />
            </div>
          )}
        </div>
        {access.demo && (
          <div className="space-y-1 px-4 pb-2">
            <DemoBanner compact />
            <DemoAttribution course={course.data} compact />
          </div>
        )}
        {missingSlide !== null && (
          <div className="px-4 pb-2">
            <Notice tone="warning">
              Slide {missingSlide} isn&apos;t in this document
              {slidesRes.data?.length ? ` (it has ${slidesRes.data.length} slides)` : ""}. Showing the start instead.
            </Notice>
          </div>
        )}
        <p role="status" aria-live="polite" className="sr-only">
          {flash ? `Showing slide ${flash.number}, on page ${flash.page}` : ""}
        </p>
        {Boolean(notesLoad.error) && (
          <div className="px-4 pb-2">
            <ErrorMessage onRetry={notesLoad.reload}>
              Couldn&apos;t load your margin notes ({errorText(notesLoad.error, "unknown error")}). Pads are
              read-only until they load, so nothing gets overwritten.
            </ErrorMessage>
          </div>
        )}
        {hasPdf && !feedback.loading && (
          <NoteCheckerBar
            currentPage={currentPage}
            runner={checkRunner}
            counts={effectiveCounts}
            disabledReason={checkDisabledReason}
            previewMode={demoPreviewMode}
            previewBusy={previewBusy}
            onInsertSample={demoPreviewMode ? insertSampleDemoNote : undefined}
            showFeedback={showFeedback}
            onShowFeedback={setShowFeedback}
            showDismissed={showDismissed}
            onShowDismissed={setShowDismissed}
            onCheck={runCheck}
            error={
              previewError ??
              feedback.dismissError ??
              (feedback.error ? errorText(feedback.error, "Couldn't load the checker's feedback.") : null)
            }
          />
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
        ) : meta.data && !hasPdf ? (
          <div className="mx-auto max-w-xl py-10">
            {meta.data.status === "failed" ? (
              <ErrorMessage>
                This file couldn&apos;t be converted to PDF{meta.data.error ? `: ${meta.data.error}` : "."}
              </ErrorMessage>
            ) : (
              <Notice>
                <p className="font-medium">Converting to PDF…</p>
                <p className="mt-1 text-fg-muted">
                  PowerPoint files are converted on the server before they can be read. This page opens the
                  document when it&apos;s ready.
                </p>
              </Notice>
            )}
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
                  slides={byPage.get(n)}
                  flash={flash?.page === n ? flash : null}
                  feedback={showFeedback ? effectiveGroups : undefined}
                  slideIndex={feedbackIndex}
                  canDismissFeedback={!access.readOnly || demoPreviewMode}
                  onDismissFeedback={dismissFeedbackItem}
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
