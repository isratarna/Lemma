"use client";

import Link from "next/link";
import { useState } from "react";
import { api, errorMessage, type Errata, type SlideIssue } from "@/lib/api";
import { slideHref } from "@/lib/citations";
import { copyText, groupIssues, issueConfidenceLabel } from "@/lib/errata";
import { useJob } from "@/lib/useJob";
import { useResource } from "@/lib/useResource";
import { Badge, Button, EmptyState, ErrorMessage, Spinner } from "@/components/ui";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";
import { JobProgress } from "./JobProgress";
import { MathText } from "./MathText";

export function ErrataSection() {
  const ws = useWorkspace();
  const { courseId, access, decks, readyKey } = ws;
  const errata = useResource<Errata>(`errata:${courseId}:${readyKey}`, (signal) =>
    api.getErrata(courseId, { signal }),
  );

  const groups = errata.data ? groupIssues(errata.data.items) : [];
  const total = groups.reduce((n, g) => n + g.issues.length, 0);

  return (
    <div className="space-y-6">
      <SectionHeader
        title="Slide mistakes"
        description="Lemma redoes the maths in your slides' worked examples. If a slide's answer doesn't add up, it's listed here so you don't learn a wrong number. Check it yourself, or send the list to your lecturer."
        actions={<CopyMarkdown courseId={courseId} disabled={total === 0} />}
      />

      {!access.readOnly && decks.length > 0 && (
        <section aria-labelledby="check-heading" className="rounded-lg border border-line bg-surface px-4 py-3">
          <h3 id="check-heading" className="text-sm font-semibold">
            Check your slides
          </h3>
          <ul className="mt-2 space-y-2">
            {decks.map((d) => (
              <DeckCheck key={d.document.id} documentId={d.document.id} filename={d.document.filename} onDone={errata.reload} />
            ))}
          </ul>
          {errata.data && (
            <p className="mt-2 text-xs text-fg-muted">
              {errata.data.slides_checked} {errata.data.slides_checked === 1 ? "slide has" : "slides have"} been
              checked so far. Slides without numbers are skipped.
            </p>
          )}
        </section>
      )}

      {errata.error && !errata.data ? (
        <ErrorMessage onRetry={errata.reload}>{errorMessage(errata.error, "Couldn't load the slide mistakes.")}</ErrorMessage>
      ) : !errata.data ? (
        <Spinner label="Loading slide mistakes" />
      ) : total === 0 ? (
        <EmptyState title={errata.data.slides_checked > 0 ? "No errors found" : "Nothing checked yet"}>
          {errata.data.slides_checked > 0
            ? `Every worked example that could be redone (${errata.data.slides_checked} slides checked) matched the slide.`
            : access.readOnly
              ? "No one has checked these slides yet."
              : "Choose “Check slides” above to re-compute the worked examples."}
        </EmptyState>
      ) : (
        <div className="space-y-6">
          <p className="text-sm text-fg-muted" role="status">
            {total} possible {total === 1 ? "error" : "errors"} in {groups.length} {groups.length === 1 ? "deck" : "decks"}.
            A flag can be wrong, so dismiss any that turn out to be false alarms.
          </p>
          {groups.map((g) => (
            <section key={g.documentId} aria-labelledby={`deck-${g.documentId}`}>
              <h3 id={`deck-${g.documentId}`} className="text-sm font-semibold tracking-wide text-fg-muted uppercase">
                {g.filename}
              </h3>
              <ul className="mt-2 space-y-3">
                {g.issues.map((issue) => (
                  <IssueCard
                    key={issue.id}
                    issue={issue}
                    readOnly={access.readOnly}
                    onDismissed={() =>
                      errata.mutate((prev) =>
                        prev ? { ...prev, items: prev.items.filter((i) => i.id !== issue.id) } : prev,
                      )
                    }
                  />
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}

function DeckCheck({ documentId, filename, onDone }: { documentId: string; filename: string; onDone: () => void }) {
  const runner = useJob({
    storageKey: `lemma:job:check-slides:${documentId}`,
    start: () => api.checkSlides(documentId),
    onDone,
  });
  return (
    <li>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="min-w-0 truncate text-sm">{filename}</span>
        <Button onClick={() => void runner.start()} disabled={runner.active}>
          {runner.active ? "Checking…" : "Check slides"}
        </Button>
      </div>
      <div className="mt-2 empty:hidden">
        <JobProgress runner={runner} label={`Checking ${filename}`} />
      </div>
    </li>
  );
}

function IssueCard({
  issue,
  readOnly,
  onDismissed,
}: {
  issue: SlideIssue;
  readOnly: boolean;
  onDismissed: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function dismiss() {
    setBusy(true);
    setError(null);
    try {
      await api.updateSlideIssue(issue.id, true);
      onDismissed();
    } catch (e) {
      setError(errorMessage(e, "Couldn't dismiss this."));
      setBusy(false);
    }
  }

  return (
    <li data-issue={issue.id} className="rounded-lg border border-line bg-surface px-4 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <Link
          href={slideHref(issue.document_id, issue.slide_number)}
          data-citation={issue.slide_id}
          className="inline-flex items-center rounded border border-accent/30 bg-accent-soft px-1.5 py-px text-xs text-accent hover:border-accent hover:bg-accent hover:text-accent-fg"
        >
          Slide {issue.slide_number}
          <span className="sr-only">
            {issue.slide_title ? `: ${issue.slide_title}` : ""} in {issue.filename}. Open in the reader
          </span>
        </Link>
        {issue.slide_title && <span className="text-sm font-medium">{issue.slide_title}</span>}
        <Badge tone={issue.confidence >= 0.85 ? "danger" : "warning"}>{issueConfidenceLabel(issue.confidence)}</Badge>
      </div>
      <p className="mt-2 text-sm">
        <MathText text={issue.claim} />
      </p>
      <dl className="mt-2 grid max-w-md grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-sm">
        <dt className="text-fg-muted">The slide says</dt>
        <dd className="tabular-nums">
          <MathText text={issue.stated} />
        </dd>
        <dt className="text-fg-muted">Re-computed</dt>
        <dd className="font-medium tabular-nums">
          <MathText text={issue.computed} />
        </dd>
      </dl>
      {issue.explanation && (
        <p className="mt-2 text-sm text-fg-muted">
          <MathText text={issue.explanation} />
        </p>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-danger">
          {error}
        </p>
      )}
      {!readOnly && (
        <div className="mt-2">
          <Button onClick={() => void dismiss()} disabled={busy}>
            {busy ? "Dismissing…" : "Dismiss: false alarm"}
          </Button>
        </div>
      )}
    </li>
  );
}

function CopyMarkdown({ courseId, disabled }: { courseId: string; disabled: boolean }) {
  const [state, setState] = useState<"idle" | "busy" | "copied" | "manual" | "error">("idle");
  const [markdown, setMarkdown] = useState("");

  async function copy() {
    setState("busy");
    try {
      const md = await api.getErrataMarkdown(courseId);
      setMarkdown(md);
      setState((await copyText(md)) ? "copied" : "manual");
    } catch {
      setState("error");
    }
  }

  return (
    <div className="flex flex-col items-end gap-2">
      <Button onClick={() => void copy()} disabled={disabled || state === "busy"}>
        {state === "busy" ? "Preparing…" : "Copy the list"}
      </Button>
      <p role="status" aria-live="polite" className="text-xs text-fg-muted empty:hidden">
        {state === "copied" && "Copied. Paste it into an email to your lecturer."}
        {state === "error" && "Couldn't get the list from the server."}
        {state === "manual" && "Your browser blocked copying. Select the text below and copy it yourself."}
      </p>
      {state === "manual" && (
        <textarea
          readOnly
          value={markdown}
          rows={8}
          aria-label="Errata as Markdown"
          onFocus={(e) => e.currentTarget.select()}
          className="w-72 max-w-full rounded-md border border-line-strong bg-surface p-2 font-mono text-xs"
        />
      )}
    </div>
  );
}
