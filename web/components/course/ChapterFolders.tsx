"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";

export interface ChapterFolder {
  documentId: string;
  name: string;
  slideCount: number;
  /** How many things (topics, note sections) are inside. */
  count: number;
}

/** The `?chapter=` value of the current page, or null for the folder view. */
export function useChapterParam(): string | null {
  const params = useSearchParams();
  return params.get("chapter");
}

export function useChapterHref(): (documentId: string | null) => string {
  const pathname = usePathname();
  return (documentId) => (documentId === null ? pathname : `${pathname}?chapter=${encodeURIComponent(documentId)}`);
}

function FolderIcon() {
  return (
    <svg aria-hidden viewBox="0 0 24 24" className="h-9 w-9 shrink-0 text-accent" fill="currentColor">
      <path
        opacity="0.35"
        d="M3 6.5A2.5 2.5 0 0 1 5.5 4h4.09a2 2 0 0 1 1.6.8l1.2 1.6a1 1 0 0 0 .8.4h5.31A2.5 2.5 0 0 1 21 9.3v8.2a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5v-11Z"
      />
      <path d="M3 9.5A1.5 1.5 0 0 1 4.5 8h15A1.5 1.5 0 0 1 21 9.5v8a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5v-8Z" />
    </svg>
  );
}

/** A grid of chapter folders; each opens `?chapter=<documentId>`. */
export function ChapterFolders({
  chapters,
  noun,
  label,
}: {
  chapters: ChapterFolder[];
  /** What's inside, singular and plural: ["topic", "topics"]. */
  noun: [string, string];
  label: string;
}) {
  const href = useChapterHref();
  return (
    <ul aria-label={label} className="grid gap-3 sm:grid-cols-2">
      {chapters.map((c) => (
        <li key={c.documentId || "other"}>
          <Link
            href={href(c.documentId)}
            data-chapter={c.documentId}
            className="flex h-full items-center gap-3 rounded-lg border border-line bg-surface px-4 py-3 transition-colors hover:border-accent hover:bg-accent-soft"
          >
            <FolderIcon />
            <span className="min-w-0 flex-1">
              <span className="block font-medium">{c.name}</span>
              <span className="block text-sm text-fg-muted">
                {c.count} {c.count === 1 ? noun[0] : noun[1]}
                {c.slideCount > 0 && ` · ${c.slideCount} ${c.slideCount === 1 ? "slide" : "slides"}`}
              </span>
            </span>
            <span aria-hidden className="text-fg-muted">
              →
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

/** "← All chapters" link shown above an opened chapter. */
export function BackToChapters({ label = "All chapters" }: { label?: string }) {
  const href = useChapterHref();
  return (
    <Link href={href(null)} className="inline-flex items-center gap-1 text-sm text-fg-muted hover:text-fg">
      <span aria-hidden>←</span> {label}
    </Link>
  );
}
