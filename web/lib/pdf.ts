/**
 * pdf.js loader (browser only).
 *
 * - pdf.js is imported dynamically so it never runs during server rendering
 *   (it touches DOM globals at import time).
 * - The worker is created with `new Worker(new URL(..., import.meta.url))`,
 *   which Turbopack and webpack both recognise: the worker file is emitted as
 *   a hashed static asset and always matches the installed pdfjs-dist version.
 * - CMaps, standard fonts and wasm decoders are copied from pdfjs-dist into
 *   public/pdfjs/ by scripts/copy-pdfjs-assets.mjs (runs on postinstall,
 *   predev and prebuild).
 */
import type { PDFDocumentLoadingTask, PDFDocumentProxy } from "pdfjs-dist";

type PdfJs = typeof import("pdfjs-dist");

let pdfjsPromise: Promise<PdfJs> | null = null;

export function loadPdfJs(): Promise<PdfJs> {
  if (typeof window === "undefined") {
    return Promise.reject(new Error("pdf.js can only be loaded in the browser"));
  }
  if (!pdfjsPromise) {
    pdfjsPromise = import("pdfjs-dist").then((pdfjs) => {
      if (!pdfjs.GlobalWorkerOptions.workerPort) {
        pdfjs.GlobalWorkerOptions.workerPort = new Worker(
          new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url),
          { type: "module" },
        );
      }
      return pdfjs;
    });
    pdfjsPromise.catch(() => {
      pdfjsPromise = null;
    });
  }
  return pdfjsPromise;
}

const ASSET_BASE = "/pdfjs";

export interface OpenPdfOptions {
  url: string;
  httpHeaders?: Record<string, string>;
}

export interface OpenedPdf {
  task: PDFDocumentLoadingTask;
  doc: Promise<PDFDocumentProxy>;
}

export async function openPdf({ url, httpHeaders }: OpenPdfOptions): Promise<OpenedPdf> {
  const pdfjs = await loadPdfJs();
  const task = pdfjs.getDocument({
    url,
    httpHeaders,
    cMapUrl: `${ASSET_BASE}/cmaps/`,
    cMapPacked: true,
    standardFontDataUrl: `${ASSET_BASE}/standard_fonts/`,
    wasmUrl: `${ASSET_BASE}/wasm/`,
    iccUrl: `${ASSET_BASE}/iccs/`,
  });
  return { task, doc: task.promise };
}
