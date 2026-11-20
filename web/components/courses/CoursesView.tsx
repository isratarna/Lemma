"use client";

import Link from "next/link";
import { useId, useState, type FormEvent } from "react";
import { api, isApiError, type Course } from "@/lib/api";
import { useResource } from "@/lib/useResource";
import { Button, EmptyState, ErrorMessage, Spinner, formatDate } from "@/components/ui";

export function CoursesView() {
  const courses = useResource<Course[]>("courses", (signal) => api.listCourses({ signal }));

  return (
    <div className="mx-auto w-full max-w-3xl px-4 py-10">
      <h1 className="text-2xl font-semibold tracking-tight">Your courses</h1>
      <p className="mt-1 text-fg-muted">
        Each course holds its slides and past papers, with your margin notes beside every page.
      </p>

      <CreateCourseForm
        onCreated={(course) => courses.mutate((prev) => [course, ...(prev ?? [])])}
      />

      <section aria-labelledby="course-list-heading" className="mt-8">
        <h2 id="course-list-heading" className="sr-only">
          Courses
        </h2>
        {courses.loading && !courses.data ? (
          <Spinner label="Loading courses" />
        ) : courses.error ? (
          <ErrorMessage onRetry={courses.reload}>
            {isApiError(courses.error) ? courses.error.message : "Couldn't load courses."}
          </ErrorMessage>
        ) : courses.data && courses.data.length === 0 ? (
          <EmptyState title="No courses yet">Create one above to get started.</EmptyState>
        ) : (
          <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
            {courses.data?.map((c) => (
              <li key={c.id}>
                <Link
                  href={`/courses/${encodeURIComponent(c.id)}`}
                  className="flex items-center justify-between gap-4 px-4 py-3 hover:bg-surface-muted"
                >
                  <span className="font-medium">{c.title}</span>
                  <span className="shrink-0 text-sm text-fg-muted">{formatDate(c.created_at)}</span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function CreateCourseForm({ onCreated }: { onCreated: (c: Course) => void }) {
  const inputId = useId();
  const errorId = useId();
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const trimmed = title.trim();
    if (!trimmed) {
      setError("Give the course a name.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const course = await api.createCourse(trimmed);
      onCreated(course);
      setTitle("");
    } catch (err) {
      setError(isApiError(err) ? err.message : "Couldn't create the course.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="mt-6" noValidate>
      <label htmlFor={inputId} className="block text-sm font-medium">
        New course
      </label>
      <div className="mt-1.5 flex gap-2">
        <input
          id={inputId}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="e.g. CSE 422: Artificial Intelligence"
          maxLength={200}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : undefined}
          className="min-w-0 flex-1 rounded-md border border-line bg-surface px-3 py-1.5 placeholder:text-fg-muted/70 focus:border-accent"
        />
        <Button type="submit" variant="primary" disabled={busy}>
          {busy ? "Creating…" : "Create"}
        </Button>
      </div>
      {error && (
        <p id={errorId} role="alert" className="mt-1.5 text-sm text-danger">
          {error}
        </p>
      )}
    </form>
  );
}
