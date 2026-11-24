"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { api, errorMessage, type Document, type DocumentKind } from "@/lib/api";
import { Button, ErrorMessage, ProgressBar, Spinner, formatDate } from "@/components/ui";
import { UploadPanel, type UploadPicker } from "@/components/courses/UploadPanel";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";
import { NoteFeedbackChip, useNoteFeedbackSummary } from "./NoteFeedbackChip";

const GROUPS: { kind: DocumentKind; title: string; add: string; empty: string }[] = [
  {
    kind: "slides",
    title: "Lecture slides",
    add: "Add slides",
    empty: "No slides yet. Add the slides or lecture notes from class: topics and study notes are made from them.",
  },
  {
    kind: "past_paper",
    title: "Past papers",
    add: "Add a past paper",
    empty:
      "No past papers yet. Add old exams to see which topics come up most, get worked answers, and practise real exam questions.",
  },
];

const docHref = (d: Document) => `/documents/${encodeURIComponent(d.id)}`;

export function DocumentsSection() {
  const { courseId, docs, access } = useWorkspace();
  const summary = useNoteFeedbackSummary(courseId, docs.data?.map((x) => x.id).join(",") ?? "");
  const picker = useRef<UploadPicker>(null);
  const list = docs.data ?? [];
  const hasFiles = list.length > 0;

  return (
    <div className="space-y-8">
      <SectionHeader
        title="Files"
        description="Your lecture slides and past exam papers. Click a file to open it: you can write or draw your own notes beside every page."
        actions={
          hasFiles &&
          !access.readOnly && (
            <a
              href="#add-files"
              className="inline-flex items-center gap-1.5 rounded-md border border-line bg-surface px-3 py-1.5 text-sm font-medium hover:border-line-strong hover:bg-surface-muted"
            >
              <span aria-hidden>+</span> Add files
            </a>
          )
        }
      />

      {docs.loading && !docs.data ? (
        <Spinner label="Loading your files" />
      ) : docs.error && !docs.data ? (
        <ErrorMessage onRetry={docs.reload}>{errorMessage(docs.error, "Couldn't load your files.")}</ErrorMessage>
      ) : !hasFiles ? null : (
        <>
          {summary && summary.checked_pads > 0 && <NoteFeedbackChip summary={summary} />}

          {GROUPS.map((g) => {
            const group = list.filter((d) => d.kind === g.kind);
            return (
              <section key={g.kind} aria-labelledby={`group-${g.kind}`}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 id={`group-${g.kind}`} className="font-semibold">
                    {g.title} <span className="font-normal text-fg-muted tabular-nums">({group.length})</span>
                  </h3>
                  {!access.readOnly && group.length > 0 && (
                    <Button variant="ghost" className="text-accent!" onClick={() => picker.current?.pick(g.kind)}>
                      <span aria-hidden>+</span> {g.add}
                    </Button>
                  )}
                </div>
                {group.length === 0 ? (
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-dashed border-line-strong px-4 py-4">
                    <p className="max-w-xl text-sm text-fg-muted">{g.empty}</p>
                    {!access.readOnly && (
                      <Button onClick={() => picker.current?.pick(g.kind)}>
                        <span aria-hidden>+</span> {g.add}
                      </Button>
                    )}
                  </div>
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
          })}

          <NextSteps courseId={courseId} docs={list} onAddPaper={() => picker.current?.pick("past_paper")} readOnly={access.readOnly} />
        </>
      )}

      {/* One upload box for both states, so its "Uploaded" list survives the first upload. */}
      {docs.data && (
        <UploadPanel
          id="add-files"
          variant={hasFiles ? "compact" : "large"}
          courseId={courseId}
          onUploaded={docs.add}
          disabled={access.readOnly}
          pickerRef={picker}
        />
      )}
    </div>
  );
}

/** Shortcuts to the main things a student can do once their slides are ready. */
function NextSteps({
  courseId,
  docs,
  onAddPaper,
  readOnly,
}: {
  courseId: string;
  docs: Document[];
  onAddPaper: () => void;
  readOnly: boolean;
}) {
  const firstSlides = docs.find((d) => d.kind === "slides" && d.status === "ready" && d.page_count > 0);
  if (!firstSlides) return null;
  const hasPapers = docs.some((d) => d.kind === "past_paper");
  const base = `/courses/${encodeURIComponent(courseId)}`;
  const cards: { title: string; text: string; href?: string; onClick?: () => void }[] = [
    { title: "Read and take notes", text: "Open your slides and write beside each page.", href: docHref(firstSlides) },
    { title: "Revise with study notes", text: "Short notes for every topic, linked to the slides.", href: `${base}/notes` },
    { title: "Test yourself", text: "A quick quiz, marked straight away.", href: `${base}/practice` },
    hasPapers
      ? { title: "See what comes up in exams", text: "Topics ranked by how often they're asked.", href: `${base}/trends` }
      : readOnly
        ? { title: "Plan until your exam", text: "A day-by-day plan for the time you have.", href: `${base}/plan` }
        : { title: "Add a past paper", text: "Find out which topics come up most.", onClick: onAddPaper },
  ];
  const cardClass =
    "block h-full w-full rounded-lg border border-line bg-surface px-4 py-3 text-left transition-colors hover:border-accent hover:bg-accent-soft";
  return (
    <section aria-labelledby="next-steps">
      <h3 id="next-steps" className="font-semibold">
        What you can do next
      </h3>
      <ul className="mt-2 grid gap-2 sm:grid-cols-2">
        {cards.map((c) => {
          const body = (
            <>
              <span className="block font-medium">
                {c.title} <span aria-hidden className="text-accent">→</span>
              </span>
              <span className="mt-0.5 block text-sm text-fg-muted">{c.text}</span>
            </>
          );
          return (
            <li key={c.title}>
              {c.href ? (
                <Link href={c.href} className={cardClass}>
                  {body}
                </Link>
              ) : (
                <button type="button" onClick={c.onClick} className={cardClass}>
                  {body}
                </button>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function describeCounts(d: Document): string {
  const parts: string[] = [];
  if (d.page_count > 0) parts.push(`${d.page_count} ${d.page_count === 1 ? "page" : "pages"}`);
  if (d.status === "ready" && d.slide_count > 0 && d.slide_count !== d.page_count) {
    parts.push(`${d.slide_count} slides`);
  }
  const added = formatDate(d.created_at);
  if (added) parts.push(`added ${added}`);
  return parts.join(" · ");
}

function FileIcon({ filename }: { filename: string }) {
  const ppt = /\.pptx?$/i.test(filename);
  return (
    <span
      aria-hidden
      className={`flex h-10 w-9 shrink-0 items-center justify-center rounded-md text-[10px] font-semibold tracking-wide ${
        ppt ? "bg-warning-soft text-warning" : "bg-danger-soft text-danger"
      }`}
    >
      {ppt ? "PPT" : "PDF"}
    </span>
  );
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
    <span className="flex min-w-0 items-center gap-3">
      <FileIcon filename={doc.filename} />
      <span className="min-w-0">
        <span className="block truncate font-medium">{doc.filename}</span>
        <span className="block text-sm text-fg-muted">{describeCounts(doc)}</span>
      </span>
    </span>
  );

  return (
    <li data-document={doc.id} data-status={doc.status}>
      <div className="flex items-center justify-between gap-3 px-4 py-3">
        {openable ? (
          <Link href={docHref(doc)} className="group min-w-0 flex-1 hover:text-accent">
            {title}
          </Link>
        ) : (
          <div className="min-w-0 flex-1">{title}</div>
        )}
        {feedback && openable && (feedback.issues > 0 || feedback.warnings > 0) && (
          <Link
            href={docHref(doc)}
            data-testid="doc-feedback"
            className="shrink-0 rounded-full bg-warning-soft px-2 py-0.5 text-xs text-warning hover:underline"
          >
            <span className="sr-only">Note checker: </span>
            {[
              feedback.issues > 0 ? `${feedback.issues} ${feedback.issues === 1 ? "mistake" : "mistakes"} in your notes` : "",
              feedback.warnings > 0 ? `${feedback.warnings} to check` : "",
            ]
              .filter(Boolean)
              .join(", ")}
          </Link>
        )}
        {doc.status === "ready" && openable ? (
          <Link
            href={docHref(doc)}
            tabIndex={-1}
            aria-hidden
            className="hidden shrink-0 rounded-md border border-line px-3 py-1 text-sm font-medium text-fg hover:border-accent hover:text-accent sm:inline-flex"
          >
            Open
          </Link>
        ) : (
          <StatusBadge doc={doc} />
        )}
      </div>
      {busy && (
        <div className="px-4 pb-3" aria-live="polite">
          <ProgressBar
            label={`Getting ${doc.filename} ready`}
            value={doc.status === "uploaded" && doc.progress === 0 ? null : doc.progress}
          />
          <p className="mt-1.5 text-xs text-fg-muted">
            Lemma is reading this file page by page. This usually takes a minute or two; you can leave this page.
          </p>
          {doc.error && (
            <p className="mt-1 text-xs text-warning">The last try failed ({doc.error}); trying again automatically.</p>
          )}
        </div>
      )}
      {failed && (
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 pb-3 text-sm" role="alert">
          <p className="min-w-0 break-words text-danger">
            {doc.error ? `Couldn't read this file: ${doc.error}` : "Couldn't read this file."}
            {retryError ? <span className="block text-xs">{errorMessage(retryError, "Retry failed.")}</span> : null}
          </p>
          {!readOnly && (
            <Button onClick={() => void retry()} disabled={retrying}>
              {retrying ? "Trying again…" : "Try again"}
            </Button>
          )}
        </div>
      )}
    </li>
  );
}

const STATUS_TEXT: Record<Document["status"], string> = {
  uploaded: "Waiting",
  processing: "Getting ready",
  ready: "Ready",
  failed: "Failed",
};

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
