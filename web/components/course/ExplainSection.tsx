"use client";

import Link from "next/link";
import { useEffect, useId, useMemo, useState, type FormEvent } from "react";
import { api, errorMessage, type ExplanationFormat, type ExplanationSummary } from "@/lib/api";
import {
  FORMAT_LABELS,
  FORMAT_OPTIONS,
  MAX_INSTRUCTIONS,
  STYLE_LABELS,
  STYLE_OPTIONS,
  formProblem,
  isActive,
  saveBlob,
  type ExplainForm,
} from "@/lib/explain";
import { useJob } from "@/lib/useJob";
import { useResource } from "@/lib/useResource";
import { Badge, Button, EmptyState, ErrorMessage, ProgressBar, Spinner, formatDate, inputClass } from "@/components/ui";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";
import { JobProgress } from "./JobProgress";

export function ExplainSection() {
  const { courseId, access, decks, slidesLoading } = useWorkspace();
  const list = useResource<ExplanationSummary[]>(`explanations:${courseId}`, (signal) =>
    api.listExplanations(courseId, { signal }),
  );
  const { reload } = list;

  // Keep the list fresh while anything in it is still being written.
  const anyActive = (list.data ?? []).some(isActive);
  useEffect(() => {
    if (!anyActive) return;
    const t = window.setInterval(reload, 3000);
    return () => window.clearInterval(t);
  }, [anyActive, reload]);

  const base = `/courses/${encodeURIComponent(courseId)}`;

  return (
    <div className="space-y-8">
      <SectionHeader
        title="Explain slides"
        description="Turn a slide file into explanation slides in easier words. Each explanation slide says which of your slides it explains, and Lemma checks that none were left out and nothing contradicts them."
      />

      {decks.length === 0 ? (
        slidesLoading ? (
          <Spinner label="Loading your slides" />
        ) : (
          <EmptyState title="No slides yet">
            <Link href={base} className="text-accent underline underline-offset-2">
              Upload lecture slides
            </Link>{" "}
            first. They need to finish processing before they can be explained.
          </EmptyState>
        )
      ) : access.readOnly ? null : (
        <NewExplanation onStarted={reload} />
      )}

      <section aria-labelledby="explanations-heading" className="space-y-3">
        <h3 id="explanations-heading" className="font-semibold">
          Your explanations
        </h3>
        {list.error && !list.data ? (
          <ErrorMessage onRetry={reload}>{errorMessage(list.error, "Couldn't load your explanations.")}</ErrorMessage>
        ) : !list.data ? (
          <Spinner label="Loading explanations" />
        ) : list.data.length === 0 ? (
          <p className="text-sm text-fg-muted">Nothing explained yet. Pick a slide file above to start.</p>
        ) : (
          <ul className="space-y-3">
            {list.data.map((e) => (
              <ExplanationCard key={e.id} item={e} readOnly={access.readOnly} onChange={reload} />
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function NewExplanation({ onStarted }: { onStarted: () => void }) {
  const { courseId, decks } = useWorkspace();
  const ids = useId();
  const [form, setForm] = useState<ExplainForm>(() => ({
    documentId: decks[0]?.document.id ?? "",
    style: "simple",
    instructions: "",
    formats: ["pdf"],
  }));
  const [touched, setTouched] = useState(false);
  // The chosen deck may disappear (deleted) or arrive late (slides still loading).
  const documentId = decks.some((d) => d.document.id === form.documentId) ? form.documentId : (decks[0]?.document.id ?? "");
  const current = { ...form, documentId };
  const problem = formProblem(current);

  const runner = useJob({
    storageKey: `lemma:job:explain:${courseId}`,
    start: async () => {
      const created = await api.createExplanation(courseId, {
        document_id: current.documentId,
        style: current.style,
        instructions: current.instructions.trim(),
        formats: current.formats,
      });
      onStarted();
      if (!created.job) throw new Error("The server didn't start the job.");
      return created.job;
    },
    onDone: onStarted,
  });

  const toggleFormat = (f: ExplanationFormat) =>
    setForm((prev) => ({
      ...prev,
      formats: prev.formats.includes(f) ? prev.formats.filter((x) => x !== f) : [...prev.formats, f],
    }));

  const submit = (ev: FormEvent) => {
    ev.preventDefault();
    setTouched(true);
    if (!problem) void runner.start();
  };

  return (
    <form onSubmit={submit} className="space-y-5 rounded-lg border border-line bg-surface p-4 sm:p-5" noValidate>
      <div>
        <label htmlFor={`${ids}-deck`} className="text-sm font-medium">
          Slide file
        </label>
        <select
          id={`${ids}-deck`}
          className={`${inputClass} mt-1.5 max-w-md`}
          value={documentId}
          onChange={(e) => setForm({ ...form, documentId: e.target.value })}
        >
          {decks.map((d) => (
            <option key={d.document.id} value={d.document.id}>
              {d.document.filename} ({d.slides.length} {d.slides.length === 1 ? "slide" : "slides"})
            </option>
          ))}
        </select>
      </div>

      <fieldset>
        <legend className="text-sm font-medium">How should it be explained?</legend>
        <div className="mt-2 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {STYLE_OPTIONS.map((s) => {
            const checked = form.style === s.value;
            return (
              <label
                key={s.value}
                className={`flex cursor-pointer gap-2.5 rounded-md border px-3 py-2.5 text-sm transition-colors ${
                  checked ? "border-accent bg-accent-soft" : "border-line hover:border-line-strong"
                }`}
              >
                <input
                  type="radio"
                  name={`${ids}-style`}
                  value={s.value}
                  checked={checked}
                  onChange={() => setForm({ ...form, style: s.value })}
                  className="mt-0.5 accent-[var(--accent)]"
                />
                <span>
                  <span className="font-medium">{s.label}</span>
                  <span className="block text-xs text-fg-muted">{s.hint}</span>
                </span>
              </label>
            );
          })}
        </div>
      </fieldset>

      <div>
        <label htmlFor={`${ids}-instructions`} className="text-sm font-medium">
          {form.style === "custom" ? "How do you want it explained?" : "Anything else? (optional)"}
        </label>
        <textarea
          id={`${ids}-instructions`}
          rows={3}
          maxLength={MAX_INSTRUCTIONS}
          className={`${inputClass} mt-1.5`}
          placeholder="For example: explain in Bangla, use cricket examples, I find the maths hard so go slowly."
          value={form.instructions}
          onChange={(e) => setForm({ ...form, instructions: e.target.value })}
          aria-invalid={touched && form.style === "custom" && !form.instructions.trim()}
        />
      </div>

      <fieldset>
        <legend className="text-sm font-medium">Download as</legend>
        <div className="mt-2 flex flex-wrap gap-x-5 gap-y-2 text-sm">
          {FORMAT_OPTIONS.map((f) => (
            <label key={f.value} className="inline-flex cursor-pointer items-center gap-2">
              <input
                type="checkbox"
                checked={form.formats.includes(f.value)}
                onChange={() => toggleFormat(f.value)}
                className="accent-[var(--accent)]"
              />
              {f.label}
            </label>
          ))}
        </div>
        <p className="mt-1.5 text-xs text-fg-muted">
          Whatever you pick, you can also read it here, next to your slides, with pads for typed and handwritten notes.
        </p>
      </fieldset>

      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" variant="primary" disabled={runner.active}>
          {runner.active ? "Explaining…" : "Explain slides"}
        </Button>
        {touched && problem && (
          <p role="alert" className="text-sm text-danger">
            {problem}
          </p>
        )}
      </div>
      <JobProgress runner={runner} label="Explaining the slides" />
    </form>
  );
}

function ExplanationCard({
  item,
  readOnly,
  onChange,
}: {
  item: ExplanationSummary;
  readOnly: boolean;
  onChange: () => void;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const done = item.status === "done";
  const name = item.document_filename.replace(/\.[^.]+$/, "");

  const download = async (format: ExplanationFormat) => {
    setBusy(format);
    setError(null);
    try {
      const { blob, filename } = await api.downloadExplanation(item.id, format);
      saveBlob(blob, filename);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(null);
    }
  };

  const remove = async () => {
    if (!window.confirm(`Delete this explanation of ${item.document_filename}? Notes written on it are deleted too.`)) return;
    setBusy("delete");
    setError(null);
    try {
      await api.deleteExplanation(item.id);
      onChange();
    } catch (e) {
      setError(e);
      setBusy(null);
    }
  };

  const formats = useMemo(() => {
    const out = new Set<ExplanationFormat>(item.formats);
    out.add("pdf"); // always made
    return FORMAT_OPTIONS.map((f) => f.value).filter((f) => out.has(f));
  }, [item.formats]);

  return (
    <li className="rounded-lg border border-line bg-surface p-4" data-explanation={item.id}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="font-medium">
            {done ? (
              <Link href={`/explanations/${encodeURIComponent(item.id)}`} className="hover:underline">
                {name}, explained
              </Link>
            ) : (
              <>{name}, explained</>
            )}
          </p>
          <p className="mt-0.5 text-sm text-fg-muted">
            {STYLE_LABELS[item.style]} · {formatDate(item.created_at)}
          </p>
          {item.instructions && (
            <p className="mt-1 text-sm text-fg-muted">
              <span className="sr-only">Your instructions: </span>“{item.instructions}”
            </p>
          )}
        </div>
        <StatusBadge item={item} />
      </div>

      {isActive(item) && (
        <ProgressBar className="mt-3" label="Explaining" value={item.job?.progress ?? 0} />
      )}
      {item.status === "failed" && item.job?.error && (
        <p className="mt-2 break-words text-sm text-danger">{item.job.error}</p>
      )}

      {done && (
        <>
          <p className="mt-2 text-sm">
            {item.slide_count} explanation {item.slide_count === 1 ? "slide" : "slides"}
            {item.issue_count > 0 && (
              <span className="text-fg-muted">
                {" "}
                · {item.issue_count} {item.issue_count === 1 ? "thing" : "things"} to double-check
              </span>
            )}
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Link
              href={`/explanations/${encodeURIComponent(item.id)}`}
              className="inline-flex items-center rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-accent-fg hover:bg-accent-hover"
            >
              Open next to the slides
            </Link>
            {formats.map((f) => (
              <Button key={f} onClick={() => void download(f)} disabled={busy !== null}>
                {busy === f ? "Downloading…" : `Download ${FORMAT_LABELS[f]}`}
              </Button>
            ))}
          </div>
        </>
      )}

      {!readOnly && !isActive(item) && (
        <div className="mt-3 border-t border-line pt-2">
          <button
            type="button"
            onClick={() => void remove()}
            disabled={busy !== null}
            className="text-xs text-fg-muted hover:text-danger disabled:opacity-50"
          >
            {busy === "delete" ? "Deleting…" : "Delete"}
          </button>
        </div>
      )}
      {error !== null && (
        <p role="alert" className="mt-2 text-sm text-danger">
          {errorMessage(error, "That didn't work. Try again.")}
        </p>
      )}
    </li>
  );
}

function StatusBadge({ item }: { item: ExplanationSummary }) {
  switch (item.status) {
    case "done":
      return <Badge tone="success">Ready</Badge>;
    case "failed":
      return <Badge tone="danger">Failed</Badge>;
    case "running":
      return <Badge tone="accent">Writing…</Badge>;
    default:
      return <Badge>Waiting to start</Badge>;
  }
}
