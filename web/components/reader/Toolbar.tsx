"use client";

import { isApiError } from "@/lib/api";
import type { SaveStatus } from "@/lib/autosave";
import { INK_COLORS, INK_SIZES, type InkSettings } from "./ink";

const seg = "inline-flex items-center rounded-md border border-line bg-surface p-0.5";
const segItem = (active: boolean) =>
  `inline-flex h-7 min-w-7 items-center justify-center rounded px-1.5 text-xs ${
    active ? "bg-accent-soft font-medium text-fg" : "text-fg-muted hover:text-fg"
  }`;

export function InkToolbar({
  value,
  onChange,
}: {
  value: InkSettings;
  onChange: (next: InkSettings) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2" aria-label="Ink tools" role="group">
      <div role="radiogroup" aria-label="Ink tool" className={seg}>
        {(["pen", "eraser"] as const).map((tool) => (
          <button
            key={tool}
            type="button"
            role="radio"
            aria-checked={value.tool === tool}
            onClick={() => onChange({ ...value, tool })}
            className={segItem(value.tool === tool)}
          >
            {tool === "pen" ? "Pen" : "Eraser"}
          </button>
        ))}
      </div>
      <div role="radiogroup" aria-label="Ink colour" className={seg}>
        {INK_COLORS.map((c) => {
          const active = value.color === c.light;
          return (
            <button
              key={c.name}
              type="button"
              role="radio"
              aria-checked={active}
              aria-label={c.name}
              title={c.name}
              onClick={() => onChange({ ...value, color: c.light, tool: "pen" })}
              className={segItem(active)}
            >
              <span
                aria-hidden
                className={`block h-3.5 w-3.5 rounded-full ${active ? "ring-2 ring-accent ring-offset-1 ring-offset-surface" : ""}`}
                style={{ background: `light-dark(${c.light}, ${c.dark})` }}
              />
            </button>
          );
        })}
      </div>
      <div role="radiogroup" aria-label="Ink size" className={seg}>
        {INK_SIZES.map((s) => (
          <button
            key={s.name}
            type="button"
            role="radio"
            aria-checked={value.size === s.value}
            aria-label={s.name}
            title={s.name}
            onClick={() => onChange({ ...value, size: s.value, tool: "pen" })}
            className={segItem(value.size === s.value)}
          >
            <span
              aria-hidden
              className="block rounded-full bg-current"
              style={{ width: 2 + s.value * 0.7, height: 2 + s.value * 0.7 }}
            />
          </button>
        ))}
      </div>
    </div>
  );
}

export const ZOOM_STEPS = [0.5, 0.67, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3];

export function ZoomControl({ zoom, onZoom }: { zoom: number; onZoom: (z: number) => void }) {
  const smaller = [...ZOOM_STEPS].reverse().find((z) => z < zoom - 0.001);
  const larger = ZOOM_STEPS.find((z) => z > zoom + 0.001);
  return (
    <div role="group" aria-label="Zoom" className={seg}>
      <button
        type="button"
        className={segItem(false)}
        onClick={() => smaller && onZoom(smaller)}
        disabled={!smaller}
        aria-label="Zoom out"
      >
        −
      </button>
      <button
        type="button"
        className={`${segItem(false)} w-14 tabular-nums`}
        onClick={() => onZoom(1)}
        aria-label={`Zoom ${Math.round(zoom * 100)}% of fit width. Reset to fit width.`}
        title="Fit width"
      >
        {zoom === 1 ? "Fit" : `${Math.round(zoom * 100)}%`}
      </button>
      <button
        type="button"
        className={segItem(false)}
        onClick={() => larger && onZoom(larger)}
        disabled={!larger}
        aria-label="Zoom in"
      >
        +
      </button>
    </div>
  );
}

export function SaveIndicator({
  status,
  error,
  onRetry,
}: {
  status: SaveStatus;
  error: unknown;
  onRetry: () => void;
}) {
  let text: string;
  let tone = "text-fg-muted";
  let dot = "bg-line-strong";
  switch (status) {
    case "idle":
      text = "Notes save automatically";
      break;
    case "pending":
    case "saving":
      text = "Saving…";
      dot = "bg-accent animate-pulse";
      break;
    case "saved":
      text = "Saved";
      dot = "bg-success";
      break;
    case "retrying": {
      const offline = !isApiError(error) || error.kind === "network";
      text = offline ? "Offline — retrying" : "Couldn't save — retrying";
      tone = "text-warning";
      dot = "bg-warning";
      break;
    }
    case "failed":
      text = `Not saved: ${isApiError(error) ? error.message : "unknown error"}`;
      tone = "text-danger";
      dot = "bg-danger";
      break;
  }
  return (
    <div className={`flex min-w-0 items-center gap-2 text-xs ${tone}`}>
      <span aria-hidden className={`h-2 w-2 shrink-0 rounded-full ${dot}`} />
      <span role="status" aria-live="polite" className="truncate" title={text}>
        {text}
      </span>
      {(status === "retrying" || status === "failed") && (
        <button
          type="button"
          onClick={onRetry}
          className="shrink-0 rounded px-1.5 py-0.5 underline underline-offset-2 hover:bg-surface-muted"
        >
          Retry now
        </button>
      )}
    </div>
  );
}
