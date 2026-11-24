"use client";

import Link from "next/link";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { api, errorMessage, type SearchHit, type SearchKind } from "@/lib/api";
import { slideHref } from "@/lib/citations";
import { useDebouncedValue } from "@/lib/hooks";
import { formatScore, highlightSnippet, normaliseQuery } from "@/lib/search";
import { useResource } from "@/lib/useResource";
import { ErrorMessage, Spinner } from "@/components/ui";
import type { Document } from "@/lib/api";

const KINDS: { value: SearchKind; label: string }[] = [
  { value: "slides", label: "Slides" },
  { value: "past_paper", label: "Past papers" },
  { value: "all", label: "Both" },
];

const DEBOUNCE_MS = 300;

function SearchIcon({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg aria-hidden viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="2" className={className}>
      <circle cx="8.5" cy="8.5" r="5.5" />
      <path d="m13 13 4 4" strokeLinecap="round" />
    </svg>
  );
}

/** True when a key press should go to a text field, not a page shortcut. */
function typingInField(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return Boolean(el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)));
}

/**
 * A small search button for the course header. It opens a search box over the
 * current page (no separate page); "/" opens it from anywhere in the course.
 */
export function CourseSearch({ courseId, docs }: { courseId: string; docs: Document[] | undefined }) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);

  const show = () => {
    if (!dialogRef.current?.open) dialogRef.current?.showModal();
    setOpen(true);
  };
  const close = () => dialogRef.current?.close();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || typingInField(e.target)) return;
      e.preventDefault();
      if (!dialogRef.current?.open) dialogRef.current?.showModal();
      setOpen(true);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <>
      <button
        type="button"
        onClick={show}
        aria-label="Search this course"
        title="Search this course (press /)"
        data-testid="open-search"
        className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-md border border-line bg-surface text-fg-muted transition-colors hover:border-line-strong hover:text-fg"
      >
        <SearchIcon />
      </button>
      <dialog
        ref={dialogRef}
        aria-label="Search this course"
        onClose={() => setOpen(false)}
        onClick={(e) => {
          // A click on the backdrop (the dialog element itself) closes it.
          if (e.target === dialogRef.current) close();
        }}
        className="mx-auto mt-[10vh] w-[min(42rem,calc(100vw-2rem))] max-w-none rounded-xl border border-line bg-canvas p-0 text-fg shadow-xl backdrop:bg-black/40"
      >
        {open && <SearchPanel courseId={courseId} docs={docs} onClose={close} />}
      </dialog>
    </>
  );
}

function SearchPanel({
  courseId,
  docs,
  onClose,
}: {
  courseId: string;
  docs: Document[] | undefined;
  onClose: () => void;
}) {
  const inputId = useId();
  const statusId = useId();
  const [text, setText] = useState("");
  const [kind, setKind] = useState<SearchKind>("all");
  const query = normaliseQuery(useDebouncedValue(text, DEBOUNCE_MS));

  const results = useResource<SearchHit[]>(query ? `search:${courseId}:${kind}:${query}` : null, (signal) =>
    api.search(courseId, query, { kind, k: 20 }, { signal }),
  );

  const filenames = useMemo(() => new Map((docs ?? []).map((d) => [d.id, d.filename])), [docs]);
  const typing = normaliseQuery(text) !== query;
  const hits = results.data;

  let status = "";
  if (query && !results.loading && hits) {
    status = `${hits.length} ${hits.length === 1 ? "result" : "results"} for “${query}”`;
  }

  return (
    <div className="flex max-h-[75vh] flex-col">
      <form role="search" onSubmit={(e) => e.preventDefault()} className="border-b border-line p-3">
        <div className="flex items-center gap-2">
          <SearchIcon className="h-4 w-4 shrink-0 text-fg-muted" />
          <label htmlFor={inputId} className="sr-only">
            Search this course
          </label>
          <input
            id={inputId}
            type="search"
            autoFocus
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Search your slides and past papers…"
            maxLength={500}
            autoComplete="off"
            aria-describedby={statusId}
            className="min-w-0 flex-1 bg-transparent py-1.5 text-base outline-none placeholder:text-fg-muted/70"
          />
          <button
            type="button"
            onClick={onClose}
            className="rounded px-2 py-1 text-xs text-fg-muted hover:bg-surface-muted hover:text-fg"
          >
            Close
          </button>
        </div>
        <fieldset className="mt-2 flex flex-wrap items-center gap-2">
          <legend className="sr-only">Search in</legend>
          <span aria-hidden className="text-xs text-fg-muted">
            Look in:
          </span>
          <div className="inline-flex rounded-md border border-line bg-surface p-0.5">
            {KINDS.map((k) => (
              <label
                key={k.value}
                className={`cursor-pointer rounded px-2.5 py-0.5 text-xs has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-accent ${
                  kind === k.value ? "bg-accent-soft font-medium text-fg" : "text-fg-muted hover:text-fg"
                }`}
              >
                <input
                  type="radio"
                  name="search-kind"
                  value={k.value}
                  checked={kind === k.value}
                  onChange={() => setKind(k.value)}
                  className="sr-only"
                />
                {k.label}
              </label>
            ))}
          </div>
        </fieldset>
      </form>

      <p id={statusId} role="status" aria-live="polite" className="sr-only">
        {status}
      </p>

      <div className="min-h-0 overflow-y-auto p-3">
        {!query ? (
          <p className="px-1 py-6 text-center text-sm text-fg-muted">
            Type a word or an idea, for example “RAID” or “how disks store data”. Lemma finds slides with the same
            meaning too, not just the exact words.
          </p>
        ) : results.error ? (
          <ErrorMessage onRetry={results.reload}>{errorMessage(results.error, "Search failed.")}</ErrorMessage>
        ) : !hits || (results.loading && !typing) ? (
          <Spinner label="Searching" />
        ) : hits.length === 0 ? (
          <p className="px-1 py-6 text-center text-sm text-fg-muted">Nothing found. Try other words.</p>
        ) : (
          <ol className="space-y-2" aria-label={`Results for ${query}`} data-testid="search-results">
            {hits.map((h) => (
              <li key={h.slide.id}>
                <Result hit={h} query={query} filename={filenames.get(h.slide.document_id)} onOpen={onClose} />
              </li>
            ))}
          </ol>
        )}
      </div>
    </div>
  );
}

function Result({
  hit,
  query,
  filename,
  onOpen,
}: {
  hit: SearchHit;
  query: string;
  filename?: string;
  onOpen: () => void;
}) {
  const { slide } = hit;
  const parts = highlightSnippet(hit.snippet || slide.text.slice(0, 240), query);
  const score = formatScore(hit.score);
  return (
    <Link
      href={slideHref(slide.document_id, slide.number)}
      onClick={onOpen}
      className="block rounded-lg border border-line bg-surface px-4 py-3 transition-colors hover:border-line-strong hover:bg-surface-muted"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <span className="min-w-0 font-medium">
          Slide {slide.number}
          {slide.title && <span className="font-normal">: {slide.title}</span>}
        </span>
        <span className="flex items-center gap-2 text-xs text-fg-muted">
          <span aria-hidden className="h-1 w-12 overflow-hidden rounded-full bg-surface-muted">
            <span className="block h-full bg-accent" style={{ width: score }} />
          </span>
          <span className="tabular-nums">{score} match</span>
        </span>
      </div>
      {filename && <p className="mt-0.5 truncate text-xs text-fg-muted">{filename}</p>}
      <p className="mt-1.5 text-sm leading-relaxed text-fg-muted">
        {parts.map((p, i) =>
          p.match ? (
            <mark key={i} className="rounded-sm bg-accent-soft px-0.5 text-fg">
              {p.text}
            </mark>
          ) : (
            <span key={i}>{p.text}</span>
          ),
        )}
      </p>
    </Link>
  );
}
