"use client";

import Link from "next/link";
import { useState } from "react";
import { api, errorMessage, type Document, type DocumentKind } from "@/lib/api";
import { Button, EmptyState, ErrorMessage, ProgressBar, Spinner, formatDate } from "@/components/ui";
import { KIND_LABELS, UploadPanel } from "@/components/courses/UploadPanel";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";
import { NoteFeedbackChip, useNoteFeedbackSummary } from "./NoteFeedbackChip";

const KIND_ORDER: DocumentKind[] = ["slides", "past_paper"];
const GROUP_TITLES: Record<DocumentKind, string> = { slides: "Slides", past_paper: "Past papers" };

const STATUS_TEXT: Record<Document["status"], string> = {
  uploaded: "Waiting to process",
  processing: "Processing",
  ready: "Ready",
  failed: "Failed",
};

export function DocumentsSection() {
  const { courseId, docs, access } = useWorkspace();
  const summary = useNoteFeedbackSummary(courseId, docs.data?.map((x) => x.id).join(",") ?? "");

  return (
    <div className="space-y-8">
      <SectionHeader
        title="Documents"
        description="Lecture slides and past papers. Each upload is read slide by slide (with OCR for image-only slides) before topics and notes are built."
      />
      <NoteFeedbackChip summary={summary} />
      <UploadPanel courseId={courseId} onUploaded={docs.add} disabled={access.readOnly} />

      {docs.loading && !docs.data ? (
        <Spinner label="Loading documents" />
      ) : docs.error && !docs.data ? (
        <ErrorMessage onRetry={docs.reload}>{errorMessage(docs.error, "Couldn't load documents.")}</ErrorMessage>
      ) : docs.data && docs.data.length === 0 ? (
        <EmptyState title="No documents yet">Upload lecture slides or a past paper to start.</EmptyState>
      ) : (
        KIND_ORDER.map((kind) => {
          const group = (docs.data ?? []).filter((d) => d.kind === kind);
          return (
            <section key={kind} aria-labelledby={`group-${kind}`}>
              <h3 id={`group-${kind}`} className="text-sm font-semibold uppercase tracking-wide text-fg-muted">
                {GROUP_TITLES[kind]} <span className="font-normal">({group.length})</span>
              </h3>
              {group.length === 0 ? (
                <p className="mt-2 text-sm text-fg-muted">
                  None yet.{!access.readOnly && <> Choose “{KIND_LABELS[kind]}” above to add one.</>}
                </p>
              ) : (
                <ul className="mt-2 divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
                  {group.map((d) => (
                    <DocumentRow
                      key={d.id}
                      doc={d}
                      readOnly={access.readOnly}
                      onChange={docs.replace}
                      feedback={summary?.by_document.find((x) => x.document_id === d.id)}
                    />
                  ))}
                </ul>
              )}
            </section>
          );
        })
      )}
    </div>
  );
}

function describeCounts(d: Document): string {
  const parts: string[] = [];
  if (d.page_count > 0) parts.push(`${d.page_count} ${d.page_count === 1 ? "page" : "pages"}`);
  else if (d.status !== "ready") parts.push("Converting");
  if (d.status === "ready" && d.slide_count > 0 && d.slide_count !== d.page_count) {
    parts.push(`${d.slide_count} slides`);
  }
  parts.push(formatDate(d.created_at));
  return parts.filter(Boolean).join(" · ");
}

function DocumentRow({
  doc,
  readOnly,
  onChange,
  feedback,
}: {
  doc: Document;
  readOnly: boolean;
  onChange: (d: Document) => void;
  feedback?: { issues: number; warnings: number };
}) {
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState<unknown>(null);
  const busy = doc.status === "uploaded" || doc.status === "processing";
  const failed = doc.status === "failed";
  // A PPTX has no pages to show until it has been converted.
  const openable = doc.page_count > 0;

  async function retry() {
    setRetrying(true);
    setRetryError(null);
    try {
      await api.ingestDocument(doc.id);
      // Polling (in the workspace) takes over from here.
      onChange({ ...doc, status: "uploaded", progress: 0 });
    } catch (e) {
      setRetryError(e);
    } finally {
      setRetrying(false);
    }
  }

  const title = (
    <span className="min-w-0">
      <span className="block truncate font-medium">{doc.filename}</span>
      <span className="text-sm text-fg-muted">{describeCounts(doc)}</span>
    </span>
  );

  return (
    <li data-document={doc.id} data-status={doc.status}>
      <div className="flex items-center justify-between gap-4 px-4 py-3">
        {openable ? (
          <Link href={`/documents/${encodeURIComponent(doc.id)}`} className="min-w-0 flex-1 hover:text-accent">
            {title}
          </Link>
        ) : (
          <div className="min-w-0 flex-1">{title}</div>
        )}
        {feedback && openable && (feedback.issues > 0 || feedback.warnings > 0) && (
          <Link
            href={`/documents/${encodeURIComponent(doc.id)}`}
            data-testid="doc-feedback"
            className="shrink-0 rounded-full bg-warning-soft px-2 py-0.5 text-xs text-warning hover:underline"
          >
            <span className="sr-only">Note checker: </span>
            {[feedback.issues > 0 ? `${feedback.issues} ${feedback.issues === 1 ? "mistake" : "mistakes"}` : "", feedback.warnings > 0 ? `${feedback.warnings} to check` : ""].filter(Boolean).join(", ")}
          </Link>
        )}
        <StatusBadge doc={doc} />
      </div>
      {busy && (
        <div className="px-4 pb-3" aria-live="polite">
          <ProgressBar
            label={`Processing ${doc.filename}`}
            value={doc.status === "uploaded" && doc.progress === 0 ? null : doc.progress}
          />
          {doc.error && (
            <p className="mt-1.5 text-xs text-warning">Last attempt failed ({doc.error}); retrying automatically.</p>
          )}
        </div>
      )}
      {failed && (
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 pb-3 text-sm" role="alert">
          <p className="min-w-0 break-words text-danger">
            {doc.error ? `Processing failed: ${doc.error}` : "Processing failed."}
            {retryError ? <span className="block text-xs">{errorMessage(retryError, "Retry failed.")}</span> : null}
          </p>
          {!readOnly && (
            <Button onClick={() => void retry()} disabled={retrying}>
              {retrying ? "Retrying…" : "Retry"}
            </Button>
          )}
        </div>
      )}
    </li>
  );
}

function StatusBadge({ doc }: { doc: Document }) {
  const tone =
    doc.status === "ready"
      ? "bg-surface-muted text-success"
      : doc.status === "failed"
        ? "bg-danger-soft text-danger"
        : "bg-warning-soft text-warning";
  const pct = Math.round(doc.progress * 100);
  return (
    <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2 py-0.5 text-xs ${tone}`}>
      <span aria-hidden>{doc.status === "ready" ? "✓" : doc.status === "failed" ? "!" : "◌"}</span>
      {STATUS_TEXT[doc.status] ?? doc.status}
      {doc.status === "processing" && <span className="tabular-nums">{pct}%</span>}
    </span>
  );
}
