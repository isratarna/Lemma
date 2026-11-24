"use client";

import { memo, useId, useRef, type RefObject } from "react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import type { NoteFeedback } from "@/lib/api";
import type { SlideIndex } from "@/lib/citations";
import { padKey } from "@/lib/feedback";
import type { EffectiveTheme } from "@/lib/theme";
import { useNearViewport } from "@/lib/hooks";
import type { PageSlides } from "@/lib/slides";
import { FeedbackPanel } from "./FeedbackPanel";
import { MarginPad, PAD_HEADER_HEIGHT } from "./MarginPad";
import { PdfPageCanvas } from "./PdfPageCanvas";
import type { InkSettings } from "./ink";
import { SIDES, useStoreValue, type NotesAutosave } from "./notes";

/** Pad width as a fraction of page width. Fixed so ink keeps its aspect ratio. */
export const PAD_RATIO = 0.36;
export const PAD_GAP = 16;

export interface PageSize {
  width: number;
  height: number;
}

interface Props {
  doc: PDFDocumentProxy;
  pageNumber: number;
  pageSize: PageSize;
  pageWidth: number;
  layout: "wide" | "narrow";
  drawerOpen: boolean;
  onToggleDrawer: (page: number) => void;
  notes: NotesAutosave;
  ink: InkSettings;
  theme: EffectiveTheme;
  readOnly: boolean;
  scrollRoot: RefObject<HTMLElement | null>;
  /** Slides on this page (from GET /documents/{id}/slides), if known. */
  slides?: PageSlides;
  /** Slide number to highlight briefly (a deep link landed here), with a token to replay it. */
  flash?: { number: number; token: number } | null;
  /** Note-checker feedback by pad (`page:side`). Shown beside the pads, never inside them. */
  feedback?: Map<string, NoteFeedback[]>;
  slideIndex?: SlideIndex;
  canDismissFeedback?: boolean;
  onDismissFeedback?: (id: string, dismissed: boolean) => void;
}

const EMPTY_INDEX: SlideIndex = { byId: new Map(), deckCount: 0 };
const noop = () => undefined;

function PageRowImpl(props: Props) {
  const { doc, pageNumber, pageSize, pageWidth, layout, drawerOpen, onToggleDrawer } = props;
  const rowRef = useRef<HTMLDivElement>(null);
  const near = useNearViewport(rowRef, props.scrollRoot);
  const drawerId = useId();
  const hasNotes = useStoreValue(props.notes.store, () => props.notes.store.hasContent(pageNumber));

  const pageHeight = Math.round((pageWidth * pageSize.height) / pageSize.width);
  const widePadWidth = Math.round(pageWidth * PAD_RATIO);
  const slides = props.slides;
  const a11yLabel = slides?.label ? `Page ${pageNumber}, ${slides.label.toLowerCase()}` : `Page ${pageNumber}`;

  const page = (
    <div className="relative" data-page-image style={{ width: pageWidth, height: pageHeight }}>
      {near ? (
        <PdfPageCanvas doc={doc} pageNumber={pageNumber} width={pageWidth} height={pageHeight} label={a11yLabel} />
      ) : (
        <div className="rounded-sm bg-white/60 page-shadow" style={{ width: pageWidth, height: pageHeight }} />
      )}
      {slides && slides.regions.length > 0 && (
        <SlideOverlay slides={slides} flash={props.flash ?? null} compact={pageWidth < 360} />
      )}
    </div>
  );

  const emptyIndex = EMPTY_INDEX;
  const feedbackFor = (side: (typeof SIDES)[number]) => props.feedback?.get(padKey(pageNumber, side)) ?? [];
  const noteCount = SIDES.reduce((n, side) => n + feedbackFor(side).filter((f) => f.status !== "ok").length, 0);

  // The checker's panel goes under its pad, in the same column but outside the pad box.
  const padColumn = (side: (typeof SIDES)[number], width: number, height: number) => (
    <div key={side} className="flex flex-col" style={{ width }}>
      {pad(side, width, height)}
      <FeedbackPanel
        page={pageNumber}
        side={side}
        items={feedbackFor(side)}
        slideIndex={props.slideIndex ?? emptyIndex}
        canDismiss={Boolean(props.canDismissFeedback)}
        onDismiss={props.onDismissFeedback ?? noop}
      />
    </div>
  );

  const pad = (side: (typeof SIDES)[number], width: number, height: number) =>
    near ? (
      <MarginPad
        key={side}
        page={pageNumber}
        side={side}
        width={width}
        height={height}
        notes={props.notes}
        ink={props.ink}
        theme={props.theme}
        readOnly={props.readOnly}
      />
    ) : (
      <div key={side} style={{ width, height: height + PAD_HEADER_HEIGHT }} />
    );

  const pageLabel = (
    <span className="text-xs tabular-nums text-fg-muted">
      Page {pageNumber}
      {slides?.label && <span> · {slides.label}</span>}
      {hasNotes && <span className="sr-only"> (has notes)</span>}
      {noteCount > 0 && (
        <span className="text-accent">
          {" "}
          · {noteCount} checker {noteCount === 1 ? "note" : "notes"}
        </span>
      )}
    </span>
  );

  if (layout === "wide") {
    return (
      <div
        ref={rowRef}
        data-page={pageNumber}
        className="mx-auto flex w-max items-start"
        style={{ gap: PAD_GAP }}
      >
        {padColumn("left", widePadWidth, pageHeight)}
        <div className="flex flex-col">
          <div className="flex items-end justify-center pb-1.5" style={{ height: PAD_HEADER_HEIGHT }}>
            {pageLabel}
          </div>
          {page}
        </div>
        {padColumn("right", widePadWidth, pageHeight)}
      </div>
    );
  }

  // Narrow: pads live in a drawer under the page, side by side, keeping the
  // same aspect ratio as in the wide layout so ink rescales without distortion.
  const drawerPadWidth = Math.floor((pageWidth - PAD_GAP) / 2);
  const drawerPadHeight = Math.round((drawerPadWidth * pageHeight) / widePadWidth);

  return (
    <div ref={rowRef} data-page={pageNumber} className="mx-auto flex w-max flex-col">
      <div className="flex items-end justify-between pb-1.5" style={{ height: PAD_HEADER_HEIGHT }}>
        {pageLabel}
        <button
          type="button"
          aria-expanded={drawerOpen}
          aria-controls={drawerId}
          onClick={() => onToggleDrawer(pageNumber)}
          className="rounded-md px-2 py-0.5 text-xs text-fg-muted hover:bg-surface-muted hover:text-fg"
        >
          {drawerOpen ? "Hide margin notes" : "Margin notes"}
          {hasNotes && !drawerOpen && (
            <span aria-hidden className="ml-1 inline-block h-1.5 w-1.5 rounded-full bg-accent align-middle" />
          )}
        </button>
      </div>
      {page}
      <div id={drawerId} hidden={!drawerOpen}>
        {drawerOpen && (
          <div className="mt-2 flex" style={{ gap: PAD_GAP, width: pageWidth }}>
            {padColumn("left", drawerPadWidth, drawerPadHeight)}
            {padColumn("right", drawerPadWidth, drawerPadHeight)}
          </div>
        )}
      </div>
    </div>
  );
}

export const PageRow = memo(PageRowImpl);

/**
 * Slide regions drawn over the page: outlines with a number label when a page
 * holds several slides, and a short highlight on the slide a deep link opened.
 */
function SlideOverlay({
  slides,
  flash,
  compact,
}: {
  slides: PageSlides;
  flash: { number: number; token: number } | null;
  compact: boolean;
}) {
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0">
      {slides.regions.map((r) => {
        const [x0, y0, x1, y1] = r.bbox;
        const flashing = flash?.number === r.number;
        return (
          <div
            key={r.id}
            data-slide={r.number}
            data-flash={flashing ? "true" : undefined}
            className="absolute"
            style={{
              left: `${x0 * 100}%`,
              top: `${y0 * 100}%`,
              width: `${(x1 - x0) * 100}%`,
              height: `${(y1 - y0) * 100}%`,
            }}
          >
            {slides.outlined && (
              <>
                <div className="absolute inset-0 rounded-[3px] border border-dashed border-accent/45" />
                <span
                  className={`absolute top-0 left-0 -translate-y-1/2 rounded bg-accent px-1 font-medium tabular-nums text-accent-fg shadow-sm ${
                    compact ? "text-[9px] leading-3" : "text-[10px] leading-4"
                  }`}
                >
                  {r.number}
                </span>
              </>
            )}
            {flashing && (
              <div
                key={flash.token}
                className="slide-flash absolute -inset-1 rounded-md bg-accent/10 ring-4 ring-accent"
              />
            )}
          </div>
        );
      })}
    </div>
  );
}
