"use client";

import { memo, useId, useRef, type RefObject } from "react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import type { EffectiveTheme } from "@/lib/theme";
import { useNearViewport } from "@/lib/hooks";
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
}

function PageRowImpl(props: Props) {
  const { doc, pageNumber, pageSize, pageWidth, layout, drawerOpen, onToggleDrawer } = props;
  const rowRef = useRef<HTMLDivElement>(null);
  const near = useNearViewport(rowRef, props.scrollRoot);
  const drawerId = useId();
  const hasNotes = useStoreValue(props.notes.store, () => props.notes.store.hasContent(pageNumber));

  const pageHeight = Math.round((pageWidth * pageSize.height) / pageSize.width);
  const widePadWidth = Math.round(pageWidth * PAD_RATIO);

  const page = near ? (
    <PdfPageCanvas doc={doc} pageNumber={pageNumber} width={pageWidth} height={pageHeight} />
  ) : (
    <div className="rounded-sm bg-white/60 page-shadow" style={{ width: pageWidth, height: pageHeight }} />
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
      {hasNotes && <span className="sr-only"> (has notes)</span>}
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
        {pad("left", widePadWidth, pageHeight)}
        <div className="flex flex-col">
          <div className="flex items-end justify-center pb-1.5" style={{ height: PAD_HEADER_HEIGHT }}>
            {pageLabel}
          </div>
          {page}
        </div>
        {pad("right", widePadWidth, pageHeight)}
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
            {pad("left", drawerPadWidth, drawerPadHeight)}
            {pad("right", drawerPadWidth, drawerPadHeight)}
          </div>
        )}
      </div>
    </div>
  );
}

export const PageRow = memo(PageRowImpl);
