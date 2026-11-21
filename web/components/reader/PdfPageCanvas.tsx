"use client";

import { useEffect, useRef, useState } from "react";
import type { PDFDocumentProxy, RenderTask } from "pdfjs-dist";

/** Browsers cap canvas area (iOS Safari ~16.7M px); stay well below. */
const MAX_CANVAS_PIXELS = 12_000_000;

interface Props {
  doc: PDFDocumentProxy;
  pageNumber: number;
  width: number;
  height: number;
  /** Accessible name, e.g. "Page 3, slides 5–8". */
  label?: string;
}

/**
 * Renders one PDF page into a fresh canvas and swaps it in when done, so
 * zooming never flashes blank: the previous bitmap stays (stretched) until the
 * sharper one is ready.
 */
export function PdfPageCanvas({ doc, pageNumber, width, height, label }: Props) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const host = hostRef.current;
    if (!host || width <= 0) return;
    let task: RenderTask | null = null;
    let cancelled = false;

    // Small delay so a burst of zoom steps renders once.
    const timer = window.setTimeout(async () => {
      try {
        const page = await doc.getPage(pageNumber);
        if (cancelled) return;
        const base = page.getViewport({ scale: 1 });
        const cssScale = width / base.width;
        let dpr = window.devicePixelRatio || 1;
        const area = base.width * base.height * (cssScale * dpr) ** 2;
        if (area > MAX_CANVAS_PIXELS) dpr *= Math.sqrt(MAX_CANVAS_PIXELS / area);
        const viewport = page.getViewport({ scale: cssScale * dpr });

        const canvas = document.createElement("canvas");
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        canvas.style.width = "100%";
        canvas.style.height = "100%";
        canvas.style.display = "block";
        canvas.setAttribute("aria-hidden", "true");

        task = page.render({ canvas, viewport });
        await task.promise;
        if (cancelled) return;
        host.replaceChildren(canvas);
        setError(null);
      } catch (e) {
        if (cancelled || (e instanceof Error && e.name === "RenderingCancelledException")) return;
        setError("This page couldn't be rendered.");
      }
    }, 60);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      task?.cancel();
    };
  }, [doc, pageNumber, width]);

  return (
    <div
      className="relative overflow-hidden rounded-sm bg-white page-shadow"
      style={{ width, height }}
      role="img"
      aria-label={label ?? `Page ${pageNumber}`}
    >
      <div ref={hostRef} className="absolute inset-0" />
      {error && (
        <p className="absolute inset-0 flex items-center justify-center p-4 text-center text-sm text-neutral-600">
          {error}
        </p>
      )}
    </div>
  );
}
