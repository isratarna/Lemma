"use client";

import { useId, useState } from "react";
import type { Side, Stroke } from "@/lib/api";
import type { EffectiveTheme } from "@/lib/theme";
import { InkCanvas } from "./InkCanvas";
import type { InkSettings } from "./ink";
import { useStoreValue, type NotesAutosave } from "./notes";

export const PAD_HEADER_HEIGHT = 32;

type Mode = "write" | "draw";

interface Props {
  page: number;
  side: Side;
  /** Size of the writing surface (excludes the header strip). */
  width: number;
  height: number;
  notes: NotesAutosave;
  ink: InkSettings;
  theme: EffectiveTheme;
  readOnly: boolean;
}

export function MarginPad({ page, side, width, height, notes, ink, theme, readOnly }: Props) {
  const { store } = notes;
  // Pads may unmount when scrolled away; the store keeps their content.
  const [text, setText] = useState(() => store.get(page, side).text);
  const [strokes, setStrokes] = useState<Stroke[]>(() => store.get(page, side).strokes);
  const [mode, setMode] = useState<Mode>(() =>
    store.get(page, side).strokes.length > 0 && !store.get(page, side).text ? "draw" : "write",
  );
  const canUndo = useStoreValue(store, () => store.canUndo(page, side));
  const textId = useId();
  const sideLabel = side === "left" ? "Left" : "Right";
  const label = `${sideLabel} margin, page ${page}`;

  const commitStrokes = (next: Stroke[], previous: Stroke[]) => {
    store.pushUndo(page, side, previous);
    setStrokes(next);
    notes.update(page, side, { text, strokes: next });
  };

  const undo = () => {
    const previous = store.popUndo(page, side);
    if (!previous) return;
    setStrokes(previous);
    notes.update(page, side, { text, strokes: previous });
  };

  return (
    <div className="flex flex-col" style={{ width }} role="group" aria-label={label}>
      <div
        className="flex items-center justify-between gap-1 px-0.5"
        style={{ height: PAD_HEADER_HEIGHT }}
      >
        <div
          role="radiogroup"
          aria-label={`${label}: input mode`}
          className="inline-flex rounded-md border border-line bg-surface p-0.5 text-xs"
        >
          {(["write", "draw"] as const).map((m) => (
            <button
              key={m}
              type="button"
              role="radio"
              aria-checked={mode === m}
              disabled={readOnly}
              onClick={() => setMode(m)}
              className={`rounded px-2 py-0.5 ${
                mode === m ? "bg-accent-soft font-medium text-fg" : "text-fg-muted hover:text-fg"
              }`}
            >
              {m === "write" ? "Write" : "Draw"}
            </button>
          ))}
        </div>
        <button
          type="button"
          onClick={undo}
          disabled={!canUndo || readOnly}
          aria-label={`Undo last ink change in ${label.toLowerCase()}`}
          title="Undo ink"
          className="whitespace-nowrap rounded px-1.5 py-0.5 text-xs text-fg-muted hover:bg-surface-muted hover:text-fg disabled:opacity-30"
        >
          <span aria-hidden>↶</span>
          {width >= 200 && " Undo"}
        </button>
      </div>

      <div
        className="pad-ruled relative overflow-hidden rounded-md ring-1 ring-line"
        style={{ width, height }}
        onKeyDown={(e) => {
          if (mode === "draw" && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
            e.preventDefault();
            undo();
          }
        }}
      >
        <label htmlFor={textId} className="sr-only">
          {label}: typed notes
        </label>
        <textarea
          id={textId}
          value={text}
          readOnly={readOnly}
          tabIndex={mode === "write" ? 0 : -1}
          onChange={(e) => {
            setText(e.target.value);
            notes.update(page, side, { text: e.target.value, strokes });
          }}
          placeholder={mode === "write" && !readOnly ? "Notes…" : undefined}
          spellCheck
          className={`absolute inset-0 h-full w-full resize-none bg-transparent px-2 text-sm leading-7 text-fg outline-none placeholder:text-fg-muted/60 focus-visible:outline-none ${
            mode === "draw" ? "pointer-events-none" : ""
          }`}
        />
        <InkCanvas
          width={width}
          height={height}
          strokes={strokes}
          settings={ink}
          interactive={mode === "draw" && !readOnly}
          theme={theme}
          label={label}
          onCommit={commitStrokes}
        />
        {mode === "draw" && (
          // Focus target so Ctrl+Z works while drawing.
          <button
            type="button"
            className="sr-only focus:not-sr-only focus:absolute focus:right-1 focus:bottom-1 focus:rounded focus:bg-surface focus:px-2 focus:text-xs"
            onClick={undo}
            disabled={!canUndo || readOnly}
          >
            Undo ink (Ctrl+Z)
          </button>
        )}
      </div>
    </div>
  );
}
