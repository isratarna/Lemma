"use client";

import { useId, useRef, useState, type DragEvent } from "react";
import { api, errorMessage, type Document, type DocumentKind } from "@/lib/api";
import { Button } from "@/components/ui";
import { UPLOAD_ACCEPT, uploadRejection } from "@/lib/upload";

export const KIND_LABELS: Record<DocumentKind, string> = {
  slides: "Slides",
  past_paper: "Past paper",
};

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
}: {
  courseId: string;
  onUploaded: (doc: Document) => void;
  /** Read-only course (demo): explain instead of offering uploads. */
  disabled?: boolean;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const kindName = useId();
  const [kind, setKind] = useState<DocumentKind>("slides");
  const [dragging, setDragging] = useState(false);
  const [items, setItems] = useState<UploadItem[]>([]);

  const update = (id: number, patch: Partial<UploadItem>) =>
    setItems((list) => list.map((it) => (it.id === id ? { ...it, ...patch } : it)));

  async function uploadFiles(files: File[]) {
    // Uploads run one at a time so errors are easy to attribute.
    for (const file of files) {
      const id = nextId++;
      const rejection = uploadRejection(file);
      if (rejection) {
        setItems((l) => [{ id, name: file.name, state: "error", message: rejection }, ...l]);
        continue;
      }
      setItems((l) => [{ id, name: file.name, state: "uploading" }, ...l]);
      try {
        const doc = await api.uploadDocument(courseId, file, kind);
        update(id, { state: "done" });
        onUploaded(doc);
      } catch (err) {
        update(id, { state: "error", message: errorMessage(err, "Upload failed.") });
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
      <section aria-labelledby="upload-heading" className="rounded-lg border border-line bg-surface p-4">
        <h2 id="upload-heading" className="font-medium">
          Uploads are off
        </h2>
        <p className="mt-1 text-sm text-fg-muted">
          This course is read-only. Create your own course to upload slides and past papers.
        </p>
      </section>
    );
  }

  return (
    <section aria-labelledby="upload-heading" className="rounded-lg border border-line bg-surface p-4">
      <h2 id="upload-heading" className="font-medium">
        Add a document
      </h2>

      <fieldset className="mt-3">
        <legend className="text-sm text-fg-muted">This is a…</legend>
        <div className="mt-1.5 inline-flex rounded-md border border-line p-0.5">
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
      </fieldset>

      <div
        onDragOver={(e) => {
          e.preventDefault();
          e.dataTransfer.dropEffect = "copy";
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={`mt-4 flex flex-col items-center justify-center gap-2 rounded-md border-2 border-dashed px-4 py-8 text-center transition-colors ${
          dragging ? "border-accent bg-accent-soft" : "border-line-strong"
        }`}
      >
        <p className="text-sm">
          Drop PDF or PowerPoint files here, or{" "}
          <Button variant="ghost" className="px-1 py-0 text-accent underline underline-offset-2" onClick={() => inputRef.current?.click()}>
            choose files
          </Button>
        </p>
        <p className="text-xs text-fg-muted">PDF or .pptx, up to 50 MB · uploaded as {KIND_LABELS[kind].toLowerCase()}</p>
        <input
          ref={inputRef}
          type="file"
          accept={UPLOAD_ACCEPT}
          multiple
          className="sr-only"
          aria-label={`Choose PDF or PowerPoint files to upload as ${KIND_LABELS[kind].toLowerCase()}`}
          onChange={(e) => {
            const files = Array.from(e.target.files ?? []);
            e.target.value = "";
            if (files.length) void uploadFiles(files);
          }}
        />
      </div>

      {items.length > 0 && (
        <ul className="mt-3 space-y-1.5 text-sm" aria-live="polite">
          {items.map((it) => (
            <li key={it.id} className="flex items-start justify-between gap-3">
              <span className="min-w-0 truncate">{it.name}</span>
              <span
                className={`shrink-0 ${
                  it.state === "error"
                    ? "text-danger"
                    : it.state === "done"
                      ? "text-success"
                      : "text-fg-muted"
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
