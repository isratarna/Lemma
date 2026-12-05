"use client";

import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { api, isApiError, type MarginNote, type MarginNoteInput, type Side, type Stroke } from "@/lib/api";
import { AutosaveQueue, type SaveStatus } from "@/lib/autosave";

export const SIDES: Side[] = ["left", "right"];

export const noteKey = (page: number, side: Side) => `${page}:${side}`;

export function parseNoteKey(key: string): { page: number; side: Side } {
  const [p, s] = key.split(":");
  return { page: Number(p), side: s === "right" ? "right" : "left" };
}

/** The server also accepts [x, y] points (pressure 0.5); always hold three values. */
function normaliseLoadedStroke(s: Stroke): Stroke {
  return {
    ...s,
    points: (s.points ?? []).map(
      (p) => [p[0], p[1], typeof p[2] === "number" ? p[2] : 0.5] as Stroke["points"][number],
    ),
  };
}

const EMPTY: MarginNoteInput = { text: "", strokes: [] };
const MAX_UNDO = 100;

/**
 * Source of truth for every margin note in the open document. Pads read from
 * it when they mount and write to it on every edit, so pads can be unmounted
 * by virtualisation without losing anything.
 */
export class NotesStore {
  private notes = new Map<string, MarginNoteInput>();
  private undo = new Map<string, Stroke[][]>();
  private listeners = new Set<() => void>();

  load(notes: MarginNote[]): void {
    for (const n of notes) {
      this.notes.set(noteKey(n.page, n.side), {
        text: n.text ?? "",
        strokes: Array.isArray(n.strokes) ? n.strokes.map(normaliseLoadedStroke) : [],
      });
    }
    this.notify();
  }

  get(page: number, side: Side): MarginNoteInput {
    return this.notes.get(noteKey(page, side)) ?? EMPTY;
  }

  set(page: number, side: Side, note: MarginNoteInput): void {
    this.notes.set(noteKey(page, side), note);
    this.notify();
  }

  /** Record the strokes before an ink edit, for undo. */
  pushUndo(page: number, side: Side, previous: Stroke[]): void {
    const key = noteKey(page, side);
    const stack = this.undo.get(key) ?? [];
    stack.push(previous);
    if (stack.length > MAX_UNDO) stack.shift();
    this.undo.set(key, stack);
    this.notify();
  }

  popUndo(page: number, side: Side): Stroke[] | undefined {
    const value = this.undo.get(noteKey(page, side))?.pop();
    this.notify();
    return value;
  }

  canUndo(page: number, side: Side): boolean {
    return (this.undo.get(noteKey(page, side))?.length ?? 0) > 0;
  }

  hasContent(page: number): boolean {
    return SIDES.some((side) => {
      const n = this.get(page, side);
      return n.text.trim().length > 0 || n.strokes.length > 0;
    });
  }

  subscribe = (fn: () => void): (() => void) => {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  };

  private notify(): void {
    for (const fn of this.listeners) fn();
  }
}

export function useStoreValue<T>(store: NotesStore, read: () => T): T {
  return useSyncExternalStore(store.subscribe, read, read);
}

/** fetch keepalive bodies are capped at 64 KiB per page; stay under it. */
const KEEPALIVE_LIMIT = 60_000;

/** Stable handle passed to pads (identity never changes for a document). */
export interface NotesAutosave {
  store: NotesStore;
  update: (page: number, side: Side, note: MarginNoteInput) => void;
  retryNow: () => void;
  /** Send pending edits now (resolves when the queue is idle). */
  flush: () => Promise<void>;
}

/**
 * Wires a NotesStore to an AutosaveQueue that PUTs each changed note, and
 * flushes pending saves on unmount, tab hide and page unload.
 */
export function useNotesAutosave(
  documentId: string,
  { localOnly = false }: { localOnly?: boolean } = {},
): {
  notes: NotesAutosave;
  status: SaveStatus;
  error: unknown;
} {
  const [store] = useState(() => new NotesStore());
  const [status, setStatus] = useState<SaveStatus>("idle");
  const [error, setError] = useState<unknown>(undefined);

  const [queue] = useState(
    () =>
      new AutosaveQueue<MarginNoteInput>({
        save: (key, note, ctx) => {
          const { page, side } = parseNoteKey(key);
          const keepalive = ctx.keepalive && JSON.stringify(note).length < KEEPALIVE_LIMIT;
          return api.saveNote(documentId, page, side, note, { keepalive });
        },
        isRetryable: (e) => (isApiError(e) ? e.retryable : true),
        onStatusChange: (s, e) => {
          setStatus(s);
          setError(e);
        },
      }),
  );

  useEffect(() => {
    const flushForUnload = () => {
      if (queue.hasUnsaved()) void queue.flush({ keepalive: true });
    };
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      if (!queue.hasUnsaved()) return;
      void queue.flush({ keepalive: true });
      // Ask the browser to confirm leaving while a save is outstanding.
      e.preventDefault();
    };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") flushForUnload();
    };
    const onOnline = () => queue.retryNow();

    window.addEventListener("beforeunload", onBeforeUnload);
    window.addEventListener("pagehide", flushForUnload);
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("online", onOnline);
    return () => {
      window.removeEventListener("beforeunload", onBeforeUnload);
      window.removeEventListener("pagehide", flushForUnload);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("online", onOnline);
      // Client-side navigation away: send what's pending now. The queue keeps
      // retrying in the background if this fails.
      void queue.flush();
    };
  }, [queue]);

  const notes = useMemo<NotesAutosave>(
    () => ({
      store,
      update: (page, side, note) => {
        store.set(page, side, note);
        if (!localOnly) queue.schedule(noteKey(page, side), note);
      },
      retryNow: () => queue.retryNow(),
      flush: () => (localOnly ? Promise.resolve() : queue.flush()),
    }),
    [store, queue, localOnly],
  );

  return { notes, status, error };
}
