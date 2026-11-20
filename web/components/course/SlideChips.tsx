import Link from "next/link";
import type { CitationLink } from "@/lib/citations";

/** Small slide-citation chips linking to the reader (`/documents/{id}?slide=N`). */
export function SlideChips({
  links,
  backfilled,
  label = "Sources",
  className = "",
}: {
  links: CitationLink[];
  /** Slide ids to mark as attached by position rather than by the model. */
  backfilled?: ReadonlySet<string>;
  /** Accessible name of the list. */
  label?: string;
  className?: string;
}) {
  if (links.length === 0) return null;
  return (
    <ul aria-label={label} className={`inline-flex flex-wrap gap-1 align-middle ${className}`}>
      {links.map((l) => {
        const isBackfilled = backfilled?.has(l.key) ?? false;
        return (
          <li key={l.key}>
            <Link
              href={l.href}
              title={isBackfilled ? `${l.description} (placed in this topic by position)` : l.description}
              data-citation={l.key}
              className={`inline-flex items-center rounded border px-1.5 py-px text-[11px] leading-4 tabular-nums transition-colors ${
                isBackfilled
                  ? "border-dashed border-line-strong text-fg-muted hover:border-accent hover:text-fg"
                  : "border-accent/30 bg-accent-soft text-accent hover:border-accent hover:bg-accent hover:text-accent-fg"
              }`}
            >
              <span aria-hidden>{l.label}</span>
              <span className="sr-only">
                {l.description}
                {isBackfilled ? " (placed by position)" : ""}
              </span>
              {isBackfilled && (
                <span aria-hidden className="ml-0.5">
                  *
                </span>
              )}
            </Link>
          </li>
        );
      })}
    </ul>
  );
}
