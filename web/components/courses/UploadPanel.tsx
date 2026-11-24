"use client";

import { useId, useImperativeHandle, useRef, useState, type DragEvent, type Ref } from "react";
import { api, errorMessage, type Document, type DocumentKind } from "@/lib/api";
import { Button } from "@/components/ui";
import { UPLOAD_ACCEPT, uploadRejection } from "@/lib/upload";

export const KIND_LABELS: Record<DocumentKind, string> = {
  slides: "Lecture slides",
  past_paper: "Past paper",
};

/** What each kind is for, in a student's words. */
export const KIND_HINTS: Record<DocumentKind, string> = {
  slides: "Slides or lecture notes from class. Topics and study notes are made from these.",
  past_paper: "An old exam. Its questions are matched to topics and given worked answers.",
};

/** Lets a button elsewhere on the page open the file picker for one kind. */
export interface UploadPicker {
  pick: (kind: DocumentKind) => void;
}

interface UploadItem {
  id: number;
  name: string;
  state: "uploading" | "done" | "error";
  message?: string;
}

let nextId = 1;

export function UploadPanel({
  courseId,
  onUploaded,
  disabled = false,
  variant = "compact",
  pickerRef,
  id,
}: {
  courseId: string;
  onUploaded: (doc: Document) => void;
  /** Read-only course (demo): explain instead of offering uploads. */
  disabled?: boolean;
  /** "large" for a course with no files yet; "compact" below an existing file list. */
  variant?: "large" | "compact";
  pickerRef?: Ref<UploadPicker>;
  id?: string;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const kindName = useId();
  const [kind, setKind] = useState<DocumentKind>("slides");
  const [dragging, setDragging] = useState(false);
  const [items, setItems] = useState<UploadItem[]>([]);
  const large = variant === "large";

  useImperativeHandle(pickerRef, () => ({
    pick: (k: DocumentKind) => {
      setKind(k);
      inputRef.current?.click();
    },
  }));

  const update = (itemId: number, patch: Partial<UploadItem>) =>
    setItems((list) => list.map((it) => (it.id === itemId ? { ...it, ...patch } : it)));

  async function uploadFiles(files: File[]) {
    // Uploads run one at a time so errors are easy to attribute.
    for (const file of files) {
      const itemId = nextId++;
      const rejection = uploadRejection(file);
      if (rejection) {
        setItems((l) => [{ id: itemId, name: file.name, state: "error", message: rejection }, ...l]);
        continue;
      }
      setItems((l) => [{ id: itemId, name: file.name, state: "uploading" }, ...l]);
      try {
        const doc = await api.uploadDocument(courseId, file, kind);
        update(itemId, { state: "done" });
        onUploaded(doc);
      } catch (err) {
        update(itemId, { state: "error", message: errorMessage(err, "Upload failed.") });
      }
    }
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDragging(false);
    const files = Array.from(e.dataTransfer.files);
    if (files.length) void uploadFiles(files);
  }

  if (disabled) {
    return (
      <section id={id} aria-labelledby="upload-heading" className="rounded-lg border border-line bg-surface p-4">
        <h2 id="upload-heading" className="text-sm font-medium">
          Uploads are off
        </h2>
        <p className="mt-1 text-sm text-fg-muted">
          This is a read-only demo course. Create your own course to upload slides and past papers.
        </p>
      </section>
    );
  }

  const kindPicker = (
    <fieldset>
      <legend className={large ? "text-sm font-medium" : "text-xs text-fg-muted"}>
        {large ? "What are you adding?" : "These files are:"}
      </legend>
      <div className="mt-1.5 inline-flex rounded-md border border-line bg-surface p-0.5">
        {(Object.keys(KIND_LABELS) as DocumentKind[]).map((k) => (
          <label
            key={k}
            className={`cursor-pointer rounded px-3 py-1 text-sm has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-accent ${
              kind === k ? "bg-accent-soft font-medium text-fg" : "text-fg-muted hover:text-fg"
            }`}
          >
            <input
              type="radio"
              name={kindName}
              value={k}
              checked={kind === k}
              onChange={() => setKind(k)}
              className="sr-only"
            />
            {KIND_LABELS[k]}
          </label>
        ))}
      </div>
      {large && <p className="mt-1.5 text-xs text-fg-muted">{KIND_HINTS[kind]}</p>}
    </fieldset>
  );

  return (
    <section
      id={id}
      aria-labelledby="upload-heading"
      className={`scroll-mt-6 rounded-lg border bg-surface ${large ? "border-line p-5" : "border-line p-4"}`}
    >
      <h2 id="upload-heading" className={large ? "text-base font-semibold" : "text-sm font-medium"}>
        {large ? "Add your first file" : "Add more files"}
      </h2>
      {large && (
        <p className="mt-1 text-sm text-fg-muted">
          Start with your lecture slides. Lemma reads every page, then splits the course into topics and writes
          study notes for you. Add past exam papers whenever you have them.
        </p>
      )}

      <div className={large ? "mt-4" : "mt-3 flex flex-wrap items-end gap-x-6 gap-y-3"}>
        {kindPicker}
        <div
          onDragOver={(e) => {
            e.preventDefault();
            e.dataTransfer.dropEffect = "copy";
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          className={`flex flex-col items-center justify-center gap-1 rounded-md border-2 border-dashed px-4 text-center transition-colors ${
            large ? "mt-4 py-10" : "min-w-0 flex-1 py-3"
          } ${dragging ? "border-accent bg-accent-soft" : "border-line-strong"}`}
        >
          <p className="text-sm">
            Drag files here, or{" "}
            <Button
              variant="ghost"
              className="px-1 py-0 text-accent underline underline-offset-2"
              onClick={() => inputRef.current?.click()}
            >
              choose files
            </Button>
          </p>
          <p className="text-xs text-fg-muted">
            PDF or PowerPoint (.pptx), up to 50 MB · added as {KIND_LABELS[kind].toLowerCase()}
          </p>
          <input
            ref={inputRef}
            type="file"
            accept={UPLOAD_ACCEPT}
            multiple
            className="sr-only"
            aria-label={`Choose PDF or PowerPoint files to add as ${KIND_LABELS[kind].toLowerCase()}`}
            onChange={(e) => {
              const files = Array.from(e.target.files ?? []);
              e.target.value = "";
              if (files.length) void uploadFiles(files);
            }}
          />
        </div>
      </div>

      {items.length > 0 && (
        <ul className="mt-3 space-y-1.5 text-sm" aria-live="polite">
          {items.map((it) => (
            <li key={it.id} className="flex items-start justify-between gap-3">
              <span className="min-w-0 truncate">{it.name}</span>
              <span
                className={`shrink-0 ${
                  it.state === "error" ? "text-danger" : it.state === "done" ? "text-success" : "text-fg-muted"
                }`}
              >
                {it.state === "uploading" ? "Uploading…" : it.state === "done" ? "Uploaded" : it.message}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
