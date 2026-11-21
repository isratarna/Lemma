"use client";

import Link from "next/link";
import { useId, useState, type FormEvent } from "react";
import { api, errorMessage, type Course } from "@/lib/api";
import { useAuth } from "@/lib/auth-state";
import { useMe } from "@/lib/me";
import { useResource } from "@/lib/useResource";
import { Button, EmptyState, ErrorMessage, Spinner, formatDate } from "@/components/ui";

export function CoursesView() {
  const auth = useAuth();
  const me = useMe();
  const canList = auth.status === "dev" || auth.status === "signed_in";
  const courses = useResource<Course[]>(canList ? `courses:${auth.status}` : null, (signal) =>
    api.listCourses({ signal }),
  );
  const demoIds = me?.demo_course_ids ?? [];
  const ownIds = new Set((courses.data ?? []).map((c) => c.id));
  const demoToShow = demoIds.filter((id) => !ownIds.has(id));

  if (auth.status === "loading") {
    return (
      <div className="mx-auto w-full max-w-3xl px-4 py-10">
        <Spinner />
      </div>
    );
  }

  if (auth.status === "anonymous") {
    return (
      <div className="mx-auto w-full max-w-3xl px-4 py-10">
        <h1 className="text-2xl font-semibold tracking-tight">Lemma</h1>
        <p className="mt-1 max-w-xl text-fg-muted">
          Upload your lecture slides and past papers. Lemma writes study notes that cite every slide, proves none
          were skipped, and leaves room in the margins for your own notes.
        </p>
        <Link
          href="/login"
          className="mt-5 inline-flex rounded-md bg-accent px-4 py-2 text-sm font-medium text-accent-fg hover:bg-accent-hover"
        >
          Sign in to start
        </Link>
        <DemoCourses ids={demoIds} loading={me === undefined} title="Try the demo" />
      </div>
    );
  }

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
          <ErrorMessage onRetry={courses.reload}>{errorMessage(courses.error, "Couldn't load courses.")}</ErrorMessage>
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
                  <span className="flex shrink-0 items-center gap-2 text-sm text-fg-muted">
                    {demoIds.includes(c.id) && (
                      <span className="rounded-full bg-accent-soft px-2 py-0.5 text-xs text-accent">Demo</span>
                    )}
                    {formatDate(c.created_at)}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>

      {demoToShow.length > 0 && <DemoCourses ids={demoToShow} loading={false} title="Demo courses" />}
    </div>
  );
}

function DemoCourses({ ids, loading, title }: { ids: string[]; loading: boolean; title: string }) {
  const key = ids.join(",");
  const demos = useResource<Course[]>(key ? `demo-courses:${key}` : null, async (signal) => {
    const list = await Promise.all(
      ids.map((id) => api.getCourse(id, { signal, noLoginRedirect: true }).catch(() => null)),
    );
    return list.filter((c): c is Course => c !== null);
  });
  if (loading) return null;
  if (!key) return null;
  return (
    <section aria-labelledby="demo-courses-heading" className="mt-10">
      <h2 id="demo-courses-heading" className="text-sm font-semibold uppercase tracking-wide text-fg-muted">
        {title}
      </h2>
      <p className="mt-1 text-sm text-fg-muted">Read-only courses anyone can open.</p>
      {!demos.data ? (
        <div className="mt-3">
          <Spinner label="Loading demo courses" />
        </div>
      ) : demos.data.length === 0 ? (
        <p className="mt-3 text-sm text-fg-muted">The demo isn&apos;t available right now.</p>
      ) : (
        <ul className="mt-3 divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
          {demos.data.map((c) => (
            <li key={c.id}>
              <Link
                href={`/courses/${encodeURIComponent(c.id)}`}
                className="flex items-center justify-between gap-4 px-4 py-3 hover:bg-surface-muted"
              >
                <span className="font-medium">{c.title}</span>
                <span className="shrink-0 rounded-full bg-accent-soft px-2 py-0.5 text-xs text-accent">Demo</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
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
      setError(errorMessage(err, "Couldn't create the course."));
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
