"use client";

import Link from "next/link";
import { api, isApiError, type Course, type Document, type DocumentKind } from "@/lib/api";
import { useResource } from "@/lib/useResource";
import { EmptyState, ErrorMessage, Spinner, formatDate } from "@/components/ui";
import { KIND_LABELS, UploadPanel } from "./UploadPanel";

const KIND_ORDER: DocumentKind[] = ["slides", "past_paper"];
const GROUP_TITLES: Record<DocumentKind, string> = {
  slides: "Slides",
  past_paper: "Past papers",
};

export function CourseView({ id }: { id: string }) {
  const course = useResource<Course>(`course:${id}`, (signal) => api.getCourse(id, { signal }));
  const docs = useResource<Document[]>(`docs:${id}`, (signal) =>
    api.listDocuments(id, { signal }),
  );

  if (course.error) {
    const notFound = isApiError(course.error) && course.error.status === 404;
    return (
      <div className="mx-auto w-full max-w-3xl px-4 py-10">
        <BackLink />
        <div className="mt-4">
          <ErrorMessage onRetry={notFound ? undefined : course.reload}>
            {notFound
              ? "This course doesn't exist, or you don't have access to it."
              : isApiError(course.error)
                ? course.error.message
                : "Couldn't load the course."}
          </ErrorMessage>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto w-full max-w-3xl px-4 py-10">
      <BackLink />
      <h1 className="mt-2 text-2xl font-semibold tracking-tight">
        {course.data ? course.data.title : <span className="text-fg-muted">Loading…</span>}
      </h1>

      <div className="mt-6">
        <UploadPanel
          courseId={id}
          onUploaded={(doc) => docs.mutate((prev) => [doc, ...(prev ?? [])])}
        />
      </div>

      <div className="mt-8 space-y-8">
        {docs.loading && !docs.data ? (
          <Spinner label="Loading documents" />
        ) : docs.error ? (
          <ErrorMessage onRetry={docs.reload}>
            {isApiError(docs.error) ? docs.error.message : "Couldn't load documents."}
          </ErrorMessage>
        ) : docs.data && docs.data.length === 0 ? (
          <EmptyState title="No documents yet">
            Upload lecture slides or a past paper to start annotating.
          </EmptyState>
        ) : (
          KIND_ORDER.map((kind) => {
            const group = (docs.data ?? []).filter((d) => d.kind === kind);
            return (
              <section key={kind} aria-labelledby={`group-${kind}`}>
                <h2 id={`group-${kind}`} className="text-sm font-semibold uppercase tracking-wide text-fg-muted">
                  {GROUP_TITLES[kind]} <span className="font-normal">({group.length})</span>
                </h2>
                {group.length === 0 ? (
                  <p className="mt-2 text-sm text-fg-muted">
                    None yet. Choose “{KIND_LABELS[kind]}” above to add one.
                  </p>
                ) : (
                  <ul className="mt-2 divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
                    {group.map((d) => (
                      <li key={d.id}>
                        <Link
                          href={`/documents/${encodeURIComponent(d.id)}`}
                          className="flex items-center justify-between gap-4 px-4 py-3 hover:bg-surface-muted"
                        >
                          <span className="min-w-0">
                            <span className="block truncate font-medium">{d.filename}</span>
                            <span className="text-sm text-fg-muted">
                              {d.page_count ? `${d.page_count} pages · ` : ""}
                              {formatDate(d.created_at)}
                            </span>
                          </span>
                          {d.status && d.status !== "ready" && (
                            <span className="shrink-0 rounded-full bg-warning-soft px-2 py-0.5 text-xs text-warning">
                              {d.status}
                            </span>
                          )}
                        </Link>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            );
          })
        )}
      </div>
    </div>
  );
}

function BackLink() {
  return (
    <Link href="/" className="text-sm text-fg-muted hover:text-fg">
      ← All courses
    </Link>
  );
}
