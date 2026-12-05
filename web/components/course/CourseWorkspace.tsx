"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, type ReactNode } from "react";
import { courseAccess, type CourseAccess } from "@/lib/access";
import { api, errorMessage, isApiError, type Course, type CourseUsage, type Document } from "@/lib/api";
import { useAuth } from "@/lib/auth-state";
import { buildSlideIndex, type Deck, type SlideIndex } from "@/lib/citations";
import { demoCourseIds, useMe } from "@/lib/me";
import { isTerminalDocumentStatus, pollWithBackoff, progressChanged } from "@/lib/poll";
import { useResource } from "@/lib/useResource";
import { ErrorMessage } from "@/components/ui";
import { CourseSearch } from "./CourseSearch";
import { DemoAttribution } from "./DemoAttribution";
import { DemoBanner } from "./DemoBanner";
import { UsagePanel } from "./UsagePanel";

export interface Workspace {
  courseId: string;
  course: Course | undefined;
  access: CourseAccess;
  docs: {
    data: Document[] | undefined;
    loading: boolean;
    error: unknown;
    reload: () => void;
    add: (doc: Document) => void;
    replace: (doc: Document) => void;
  };
  /** Ready slide decks, in upload order, with their slides. */
  decks: Deck[];
  slideIndex: SlideIndex;
  slidesLoading: boolean;
  slidesError: unknown;
  reloadSlides: () => void;
  /** Changes whenever a document finishes processing (use in resource keys). */
  readyKey: string;
  usage: { data: CourseUsage | undefined; error: unknown; loading: boolean; reload: () => void };
}

const WorkspaceContext = createContext<Workspace | null>(null);

export function useWorkspace(): Workspace {
  const ws = useContext(WorkspaceContext);
  if (!ws) throw new Error("useWorkspace must be used inside <CourseWorkspace>");
  return ws;
}

/**
 * The course sidebar, in the order a student works: their files, then learning
 * the material, then exams, then practice. Each item has a short plain-language
 * hint so nobody has to guess what a page is for.
 */
const SECTION_GROUPS: {
  label: string;
  items: { slug: string; label: string; hint: string; also?: string[] }[];
}[] = [
  {
    label: "Your course",
    items: [{ slug: "", label: "Files", hint: "Your slides and past papers" }],
  },
  {
    label: "Learn",
    items: [
      { slug: "explain", label: "Explain slides", hint: "Your slides in easier words" },
      { slug: "topics", label: "Topics", hint: "Each chapter, topic by topic" },
      { slug: "notes", label: "Study notes", hint: "Short revision notes", also: ["coverage"] },
      { slug: "errata", label: "Slide mistakes", hint: "Errors in your slides" },
    ],
  },
  {
    label: "Exams",
    items: [
      { slug: "papers", label: "Past papers", hint: "Old exams, with answers" },
      { slug: "trends", label: "Exam trends", hint: "What comes up most often" },
    ],
  },
  {
    label: "Practise",
    items: [
      { slug: "triage", label: "Exam triage", hint: "Exam in __ hours · marks/hr" },
      { slug: "practice", label: "Quiz", hint: "Test yourself" },
      { slug: "reviews", label: "Review mistakes", hint: "Go over what you got wrong" },
      { slug: "plan", label: "Study plan", hint: "Day by day until your exam" },
    ],
  },
];

export function CourseWorkspace({ id, children }: { id: string; children: ReactNode }) {
  const auth = useAuth();
  const me = useMe();
  const course = useResource<Course>(`course:${id}`, (signal) => api.getCourse(id, { signal }));
  const docs = useResource<Document[]>(`docs:${id}`, (signal) => api.listDocuments(id, { signal }));
  const { mutate: mutateDocs } = docs;

  // Poll every document that is still processing, each with its own backoff.
  const pendingKey = (docs.data ?? [])
    .filter((d) => !isTerminalDocumentStatus(d.status))
    .map((d) => d.id)
    .sort()
    .join(",");
  const pollers = useRef(new Map<string, AbortController>());
  useEffect(() => {
    const active = pollers.current;
    const want = new Set(pendingKey ? pendingKey.split(",") : []);
    for (const [docId, ctrl] of active) {
      if (!want.has(docId)) {
        ctrl.abort();
        active.delete(docId);
      }
    }
    for (const docId of want) {
      if (active.has(docId)) continue;
      const ctrl = new AbortController();
      active.set(docId, ctrl);
      pollWithBackoff((signal) => api.getDocument(docId, { signal }), {
        isDone: (d) => isTerminalDocumentStatus(d.status),
        onUpdate: (d) => {
          if (!ctrl.signal.aborted) mutateDocs((list) => list?.map((x) => (x.id === d.id ? d : x)));
        },
        changed: progressChanged,
        isRetryableError: (e) => (isApiError(e) ? e.retryable : true),
        signal: ctrl.signal,
        delayFirst: true,
        initialMs: 1000,
        maxMs: 8000,
      })
        .catch(() => undefined)
        .finally(() => {
          if (active.get(docId) === ctrl) active.delete(docId);
        });
    }
  }, [pendingKey, mutateDocs]);
  useEffect(() => {
    const active = pollers.current;
    return () => {
      for (const ctrl of active.values()) ctrl.abort();
      active.clear();
    };
  }, []);

  const readyDecks = (docs.data ?? []).filter((d) => d.kind === "slides" && d.status === "ready");
  const readyKey = readyDecks.map((d) => `${d.id}:${d.slide_count}`).join(",");
  const slides = useResource<Deck[]>(docs.data ? `slides:${id}:${readyKey}` : null, (signal) =>
    Promise.all(
      readyDecks.map(async (d) => ({ document: d, slides: await api.listSlides(d.id, { signal }) })),
    ),
  );
  const usage = useResource<CourseUsage>(`usage:${id}:${readyKey}`, (signal) => api.getUsage(id, { signal }));

  const add = useCallback((doc: Document) => mutateDocs((prev) => [...(prev ?? []), doc]), [mutateDocs]);
  const replace = useCallback(
    (doc: Document) => mutateDocs((prev) => prev?.map((d) => (d.id === doc.id ? doc : d))),
    [mutateDocs],
  );

  const decks = useMemo(() => slides.data ?? [], [slides.data]);
  const slideIndex = useMemo(() => buildSlideIndex(decks), [decks]);
  const access = courseAccess(course.data, auth, demoCourseIds(me));

  const value: Workspace = {
    courseId: id,
    course: course.data,
    access,
    docs: { data: docs.data, loading: docs.loading, error: docs.error, reload: docs.reload, add, replace },
    decks,
    slideIndex,
    slidesLoading: slides.loading,
    slidesError: slides.error,
    reloadSlides: slides.reload,
    readyKey,
    usage: { data: usage.data, error: usage.error, loading: usage.loading, reload: usage.reload },
  };

  if (course.error) {
    const notFound = isApiError(course.error) && course.error.status === 404;
    return (
      <div className="mx-auto w-full max-w-3xl px-4 py-10">
        <BackLink />
        <div className="mt-4">
          <ErrorMessage onRetry={notFound ? undefined : course.reload}>
            {notFound
              ? "This course doesn't exist, or you don't have access to it."
              : errorMessage(course.error, "Couldn't load the course.")}
          </ErrorMessage>
        </div>
      </div>
    );
  }

  return (
    <WorkspaceContext.Provider value={value}>
      <div className="mx-auto w-full max-w-6xl px-4 pt-6 pb-16 md:pt-8">
        <BackLink />
        <div className="mt-2 flex items-start justify-between gap-4">
          <h1 className="min-w-0 text-2xl font-semibold tracking-tight">
            {course.data ? course.data.title : <span className="text-fg-muted">Loading…</span>}
          </h1>
          <CourseSearch courseId={id} docs={docs.data} />
        </div>
        {access.demo && (
          <div className="mt-4 space-y-2">
            <DemoBanner />
            <DemoAttribution course={course.data} />
          </div>
        )}
        <div className="mt-6 md:grid md:grid-cols-[12rem_minmax(0,1fr)] md:gap-10">
          <aside className="md:sticky md:top-6 md:self-start">
            <SectionNav courseId={id} />
            <UsagePanel className="mt-8 hidden md:block" />
          </aside>
          <div className="mt-6 min-w-0 md:mt-0">
            {children}
            <UsagePanel className="mt-12 md:hidden" />
          </div>
        </div>
      </div>
    </WorkspaceContext.Provider>
  );
}

function SectionNav({ courseId }: { courseId: string }) {
  const pathname = usePathname();
  const base = `/courses/${encodeURIComponent(courseId)}`;
  const isAt = (slug: string) => {
    const href = `${base}/${slug}`;
    return pathname === href || pathname.startsWith(`${href}/`);
  };
  return (
    <nav aria-label="Course sections" className="flex flex-wrap gap-1 md:block md:space-y-5">
      {SECTION_GROUPS.map((group) => (
        <div key={group.label} className="contents md:block">
          <p className="hidden px-3 pb-1 text-[11px] font-semibold tracking-wide text-fg-muted uppercase md:block">
            {group.label}
          </p>
          <ul aria-label={group.label} className="contents md:flex md:flex-col md:gap-0.5">
            {group.items.map((s) => {
              const href = s.slug ? `${base}/${s.slug}` : base;
              const current = s.slug
                ? isAt(s.slug) || (s.also ?? []).some(isAt)
                : pathname === base || pathname === `${base}/`;
              const hintId = `nav-hint-${s.slug || "files"}`;
              return (
                <li key={s.slug} className="shrink-0">
                  <Link
                    href={href}
                    aria-current={current ? "page" : undefined}
                    aria-describedby={hintId}
                    className={`block rounded-md px-2.5 py-1 text-sm whitespace-nowrap md:px-3 md:py-1.5 transition-colors md:whitespace-normal ${
                      current
                        ? "bg-accent-soft font-medium text-fg"
                        : "text-fg-muted hover:bg-surface-muted hover:text-fg"
                    }`}
                  >
                    {s.label}
                    <span id={hintId} aria-hidden className="hidden text-xs font-normal text-fg-muted md:block">
                      {s.hint}
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}

function BackLink() {
  return (
    <Link href="/" className="text-sm text-fg-muted hover:text-fg">
      ← All courses
    </Link>
  );
}

/** Section heading row shared by the workspace pages. */
export function SectionHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
      <div className="min-w-0 max-w-2xl">
        <h2 className="text-lg font-semibold tracking-tight">{title}</h2>
        {description && <div className="mt-1 text-sm text-fg-muted">{description}</div>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}
