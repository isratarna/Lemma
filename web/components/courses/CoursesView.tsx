"use client";

import Link from "next/link";
import { useId, useState, type FormEvent } from "react";
import { api, errorMessage, type Course } from "@/lib/api";
import { useAuth } from "@/lib/auth-state";
import { useMe } from "@/lib/me";
import { useResource } from "@/lib/useResource";
import { Button, ErrorMessage, Spinner, formatDate } from "@/components/ui";

export function CoursesView() {
  const auth = useAuth();
  const me = useMe();
  const isAnonymous = auth.status === "anonymous" || (auth.status === "dev" && me?.anonymous === true);
  const canList = !isAnonymous && (auth.status === "dev" || auth.status === "signed_in");
  const courses = useResource<Course[]>(canList ? `courses:${auth.status}` : null, (signal) =>
    api.listCourses({ signal }),
  );
  const demoIds = me?.demo_course_ids ?? [];
  const demoKey = demoIds.join(",");
  const demos = useResource<Course[]>(demoKey ? `demo-courses:${demoKey}` : null, async (signal) => {
    const list = await Promise.all(
      demoIds.map((id) => api.getCourse(id, { signal, noLoginRedirect: true })),
    );
    return list;
  });
  const ownIds = new Set((courses.data ?? []).map((c) => c.id));
  const demoToShow = demoIds.filter((id) => !ownIds.has(id));
  const firstDemo = demos.data?.[0];

  if (auth.status === "loading" || (auth.status === "dev" && me === undefined)) {
    return (
      <div className="mx-auto w-full max-w-3xl px-4 py-10">
        <Spinner />
      </div>
    );
  }

  if (isAnonymous) {
    return (
      <div className="mx-auto w-full max-w-3xl px-4 py-10">
        <h1 className="text-3xl font-semibold tracking-tight">Lemma</h1>
        <p className="mt-2 max-w-xl text-lg text-fg">
          Study from your own slides. Miss nothing. Trust every answer.
        </p>
        <p className="mt-2 max-w-xl text-sm text-fg-muted">
          Upload your lecture slides and past papers for exam triage by marks per hour, cited notes that prove no slide
          was skipped, code-verified exam answers, and margin notes that stay yours.
        </p>
        <div className="mt-6 flex flex-wrap items-center gap-3">
          {firstDemo ? (
            <Link
              href={`/courses/${encodeURIComponent(firstDemo.id)}`}
              data-testid="try-demo"
              className="inline-flex items-center gap-2 rounded-md bg-accent px-4 py-2 text-sm font-medium text-accent-fg hover:bg-accent-hover"
            >
              Try the demo
              <span aria-hidden>→</span>
            </Link>
          ) : demoKey && !demos.error ? (
            <span className="inline-flex items-center rounded-md border border-line bg-surface px-4 py-2 text-sm text-fg-muted">
              <Spinner label="Preparing demo" />
            </span>
          ) : null}
          <Link
            href="/login"
            className="inline-flex items-center rounded-md border border-line bg-surface px-4 py-2 text-sm font-medium text-fg hover:border-line-strong hover:bg-surface-muted"
          >
            {demoKey ? "Sign in to upload your own" : "Sign in to start"}
          </Link>
        </div>
        <DemoCourses ids={demoIds} loading={me === undefined} demos={demos} title="Interactive demo" />
      </div>
    );
  }

  return (
    <div className="mx-auto w-full max-w-3xl px-4 py-10">
      <h1 className="text-2xl font-semibold tracking-tight">Your courses</h1>
      <p className="mt-1 text-fg-muted">
        Make one course per subject. Open a course to add its slides and past papers, read them with your own notes
        beside every page, and practise for the exam.
      </p>

      {courses.loading && !courses.data ? (
        <div className="mt-8">
          <Spinner label="Loading courses" />
        </div>
      ) : courses.error ? (
        <div className="mt-8">
          <ErrorMessage onRetry={courses.reload}>{errorMessage(courses.error, "Couldn't load courses.")}</ErrorMessage>
        </div>
      ) : courses.data && courses.data.length === 0 ? (
        <div className="mt-8 rounded-lg border border-line bg-surface p-5">
          <h2 className="text-base font-semibold">Start with your first course</h2>
          <p className="mt-1 text-sm text-fg-muted">Give it the subject&apos;s name or code. You can add files next.</p>
          <CreateCourseForm onCreated={(course) => courses.mutate((prev) => [course, ...(prev ?? [])])} />
        </div>
      ) : (
        <>
          <section aria-labelledby="course-list-heading" className="mt-8">
            <h2 id="course-list-heading" className="sr-only">
              Courses
            </h2>
            <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
              {courses.data?.map((c) => (
                <li key={c.id}>
                  <Link
                    href={`/courses/${encodeURIComponent(c.id)}`}
                    className="flex items-center justify-between gap-4 px-4 py-3 hover:bg-surface-muted"
                  >
                    <span className="min-w-0">
                      <span className="block truncate font-medium">{c.title}</span>
                      <span className="block text-sm text-fg-muted">Made {formatDate(c.created_at)}</span>
                    </span>
                    <span className="flex shrink-0 items-center gap-2 text-sm text-fg-muted">
                      {demoIds.includes(c.id) && (
                        <span className="rounded-full bg-accent-soft px-2 py-0.5 text-xs text-accent">Demo</span>
                      )}
                      <span aria-hidden>→</span>
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </section>
          <section aria-labelledby="new-course-heading" className="mt-6 rounded-lg border border-dashed border-line-strong p-4">
            <h2 id="new-course-heading" className="text-sm font-medium">
              Add another course
            </h2>
            <CreateCourseForm onCreated={(course) => courses.mutate((prev) => [course, ...(prev ?? [])])} />
          </section>
        </>
      )}

      {demoToShow.length > 0 && <DemoCourses ids={demoToShow} loading={false} demos={demos} title="Demo courses" />}
    </div>
  );
}

function DemoCourses({
  ids,
  loading,
  demos,
  title,
}: {
  ids: string[];
  loading: boolean;
  demos: { data: Course[] | undefined; error: unknown; reload: () => void };
  title: string;
}) {
  if (loading || ids.length === 0) return null;
  const visible = (demos.data ?? []).filter((c) => ids.includes(c.id));
  return (
    <section aria-labelledby="demo-courses-heading" className="mt-10">
      <h2 id="demo-courses-heading" className="text-sm font-semibold uppercase tracking-wide text-fg-muted">
        {title}
      </h2>
      <p className="mt-1 text-sm text-fg-muted">
        Explore MIT OCW 6.041 immediately with no sign-up required.
      </p>
      {demos.error && !demos.data ? (
        <div className="mt-3">
          <ErrorMessage onRetry={demos.reload}>
            {errorMessage(demos.error, "Couldn't load the demo courses.")}
          </ErrorMessage>
        </div>
      ) : !demos.data ? (
        <div className="mt-3">
          <Spinner label="Loading demo courses" />
        </div>
      ) : visible.length === 0 ? (
        <p className="mt-3 text-sm text-fg-muted">The demo isn&apos;t available right now.</p>
      ) : (
        <ul className="mt-3 divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
          {visible.map((c) => (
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
    <form onSubmit={submit} className="mt-3" noValidate>
      <label htmlFor={inputId} className="sr-only">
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
