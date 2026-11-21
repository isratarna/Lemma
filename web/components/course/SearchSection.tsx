"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useId, useMemo, useState } from "react";
import { api, errorMessage, type SearchHit, type SearchKind } from "@/lib/api";
import { slideHref } from "@/lib/citations";
import { useDebouncedValue } from "@/lib/hooks";
import { formatScore, highlightSnippet, normaliseQuery } from "@/lib/search";
import { useResource } from "@/lib/useResource";
import { EmptyState, ErrorMessage, Spinner } from "@/components/ui";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";

const KINDS: { value: SearchKind; label: string }[] = [
  { value: "slides", label: "Slides" },
  { value: "past_paper", label: "Past papers" },
  { value: "all", label: "Both" },
];

const DEBOUNCE_MS = 300;

function readKind(raw: string | null): SearchKind {
  return raw === "past_paper" || raw === "all" ? raw : "slides";
}

export function SearchSection() {
  const { courseId, docs } = useWorkspace();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const inputId = useId();
  const statusId = useId();

  const [text, setText] = useState(() => params.get("q") ?? "");
  const [kind, setKind] = useState<SearchKind>(() => readKind(params.get("kind")));
  const query = normaliseQuery(useDebouncedValue(text, DEBOUNCE_MS));

  // Keep the URL in step, so a search can be shared or survives going back.
  useEffect(() => {
    const next = new URLSearchParams();
    if (query) next.set("q", query);
    if (kind !== "slides") next.set("kind", kind);
    const qs = next.toString();
    if (qs !== params.toString()) router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  }, [query, kind, params, pathname, router]);

  const results = useResource<SearchHit[]>(query ? `search:${courseId}:${kind}:${query}` : null, (signal) =>
    api.search(courseId, query, { kind, k: 20 }, { signal }),
  );

  const filenames = useMemo(() => new Map((docs.data ?? []).map((d) => [d.id, d.filename])), [docs.data]);
  const typing = normaliseQuery(text) !== query;
  const hits = results.data;

  let status = "";
  if (query && !results.loading && hits) {
    status = `${hits.length} ${hits.length === 1 ? "result" : "results"} for “${query}”`;
  }

  return (
    <div className="space-y-6">
      <SectionHeader
        title="Search"
        description="Find the slides that mention an idea, by keyword and by meaning."
      />

      <form
        role="search"
        onSubmit={(e) => e.preventDefault()}
        className="flex flex-col gap-3 sm:flex-row sm:items-end"
      >
        <div className="min-w-0 flex-1">
          <label htmlFor={inputId} className="block text-sm font-medium">
            Search this course
          </label>
          <input
            id={inputId}
            type="search"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="e.g. conditional probability"
            maxLength={500}
            autoComplete="off"
            aria-describedby={statusId}
            className="mt-1.5 w-full rounded-md border border-line bg-surface px-3 py-2 placeholder:text-fg-muted/70 focus:border-accent"
          />
        </div>
        <fieldset>
          <legend className="sr-only">Search in</legend>
          <div className="inline-flex rounded-md border border-line bg-surface p-0.5">
            {KINDS.map((k) => (
              <label
                key={k.value}
                className={`cursor-pointer rounded px-3 py-1.5 text-sm has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-accent ${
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

      {!query ? (
        <p className="text-sm text-fg-muted">Type at least two characters to search.</p>
      ) : results.error ? (
        <ErrorMessage onRetry={results.reload}>{errorMessage(results.error, "Search failed.")}</ErrorMessage>
      ) : !hits || (results.loading && !typing) ? (
        <Spinner label="Searching" />
      ) : hits.length === 0 ? (
        <EmptyState title="No matches">Try other words, or search past papers too.</EmptyState>
      ) : (
        <ol className="space-y-2" aria-label={`Results for ${query}`} data-testid="search-results">
          {hits.map((h) => (
            <li key={h.slide.id}>
              <Result hit={h} query={query} filename={filenames.get(h.slide.document_id)} />
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function Result({ hit, query, filename }: { hit: SearchHit; query: string; filename?: string }) {
  const { slide } = hit;
  const parts = highlightSnippet(hit.snippet || slide.text.slice(0, 240), query);
  const score = formatScore(hit.score);
  return (
    <Link
      href={slideHref(slide.document_id, slide.number)}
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
