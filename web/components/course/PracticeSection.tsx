"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useId, useMemo, useState } from "react";
import {
  api,
  errorMessage,
  isApiError,
  type AttemptResult,
  type KnowledgeChange,
  type Quiz,
  type QuizItem,
  type QuizMode,
  type QuizSummary,
  type Topic,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-state";
import { groupByChapter } from "@/lib/chapters";
import { citationLinks, type SlideIndex } from "@/lib/citations";
import {
  CREDIT_LABEL,
  creditLevel,
  creditPercent,
  itemBestCredit,
  knowledgeDelta,
  marksAwarded,
  nextUnanswered,
  quizTally,
  type CreditLevel,
} from "@/lib/grading";
import { PollAbortedError, pollWithBackoff } from "@/lib/poll";
import { useResource } from "@/lib/useResource";
import { Badge, Button, EmptyState, ErrorMessage, Notice, ProgressBar, Spinner, formatDate, inputClass, type BadgeTone } from "@/components/ui";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";
import { MathText } from "./MathText";
import { SlideChips } from "./SlideChips";
import { VerdictPill } from "./VerifierPill";

const MODES: { value: QuizMode; label: string; hint: string }[] = [
  { value: "mixed", label: "Both", hint: "Real past-paper questions first, then new ones to fill the gaps." },
  { value: "past_paper", label: "Past papers only", hint: "Real questions from your uploaded papers." },
  { value: "generated", label: "New questions", hint: "Fresh questions written from your slides, in the style of your exams." },
];

const MODE_LABEL: Record<QuizMode, string> = {
  mixed: "Both",
  past_paper: "Past papers",
  generated: "New questions",
};

export function PracticeSection() {
  const { courseId } = useWorkspace();
  const params = useSearchParams();
  const quizId = params.get("quiz");
  // Topic pages link here with ?topics=<id>,<id> to start from those topics.
  const presetTopics = params.get("topics");
  const auth = useAuth();
  const router = useRouter();
  const base = `/courses/${encodeURIComponent(courseId)}/practice`;
  const canPractise = auth.status === "dev" || auth.status === "signed_in";

  return (
    <div className="space-y-6">
      <SectionHeader
        title="Quiz"
        description="Answer questions one at a time. Each answer is marked straight away (with part marks), shown next to the right answer and the slides to read again."
      />
      {auth.status === "anonymous" && (
        <Notice>Sign in to practise. Your answers and progress are saved to your account.</Notice>
      )}
      {quizId ? (
        <QuizRunner key={quizId} quizId={quizId} courseId={courseId} onExit={() => router.push(base)} />
      ) : (
        <>
          <QuizBuilder
            key={presetTopics ?? ""}
            courseId={courseId}
            disabled={!canPractise}
            initialTopics={presetTopics ? presetTopics.split(",").filter(Boolean) : []}
            onCreated={(id) => router.push(`${base}?quiz=${id}`)}
          />
          <PastQuizzes courseId={courseId} base={base} />
        </>
      )}
    </div>
  );
}

function QuizBuilder({
  courseId,
  disabled,
  initialTopics,
  onCreated,
}: {
  courseId: string;
  disabled: boolean;
  initialTopics: string[];
  onCreated: (quizId: string) => void;
}) {
  const ws = useWorkspace();
  const topics = useResource<Topic[]>(`topics:${courseId}:${ws.readyKey}`, (signal) =>
    api.listTopics(courseId, { signal }),
  );
  const [selected, setSelected] = useState<Set<string>>(() => new Set(initialTopics));
  const [size, setSize] = useState("10");
  const [mode, setMode] = useState<QuizMode>("mixed");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sizeId = useId();
  const sizeNumber = Number(size);
  const sizeOk = Number.isInteger(sizeNumber) && sizeNumber >= 1 && sizeNumber <= 30;
  const list = topics.data ?? [];
  const chapters = useMemo(
    () => groupByChapter(ws.decks, topics.data ?? [], (t) => t.slide_ids, ws.slideIndex).filter((c) => c.items.length > 0),
    [ws.decks, topics.data, ws.slideIndex],
  );
  const toggle = (topicId: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(topicId)) next.delete(topicId);
      else next.add(topicId);
      return next;
    });
  const toggleChapter = (ids: string[]) =>
    setSelected((prev) => {
      const next = new Set(prev);
      const all = ids.every((i) => next.has(i));
      for (const i of ids) {
        if (all) next.delete(i);
        else next.add(i);
      }
      return next;
    });

  async function start(e: React.FormEvent) {
    e.preventDefault();
    if (!sizeOk) return;
    setBusy(true);
    setError(null);
    try {
      const quiz = await api.createQuiz(courseId, { topic_ids: [...selected], size: sizeNumber, mode });
      onCreated(quiz.id);
    } catch (err) {
      setError(errorMessage(err, "Couldn't build the quiz."));
      setBusy(false);
    }
  }

  return (
    <form onSubmit={start} className="space-y-5 rounded-lg border border-line bg-surface p-4" aria-label="Build a quiz">
      <h3 className="text-base font-semibold">Make a quiz</h3>

      <fieldset>
        <legend className="mb-1 text-sm font-medium">Which topics?</legend>
        {topics.error && !topics.data ? (
          <ErrorMessage onRetry={topics.reload}>{errorMessage(topics.error, "Couldn't load topics.")}</ErrorMessage>
        ) : !topics.data ? (
          <Spinner label="Loading topics" />
        ) : list.length === 0 ? (
          <p className="text-sm text-fg-muted">No topics yet. The quiz will draw on the whole course.</p>
        ) : (
          <>
            <div className="mb-2 flex flex-wrap items-center gap-3 text-sm">
              <span className="text-fg-muted">
                {selected.size === 0 ? "None ticked, so the quiz covers the whole course" : `${selected.size} ticked`}
              </span>
              <button type="button" className="text-accent underline underline-offset-2" onClick={() => setSelected(new Set(list.map((t) => t.id)))}>
                Select all
              </button>
              <button type="button" className="text-accent underline underline-offset-2" onClick={() => setSelected(new Set())}>
                Clear
              </button>
            </div>
            <div className="max-h-80 space-y-3 overflow-y-auto rounded-md border border-line p-2">
              {(chapters.length > 0 ? chapters : [{ documentId: "all", name: "", slideCount: 0, items: list }]).map((c) => {
                const ids = c.items.map((t) => t.id);
                const allTicked = ids.length > 0 && ids.every((i) => selected.has(i));
                return (
                  <div key={c.documentId || "other"}>
                    {chapters.length > 1 && (
                      <div className="flex flex-wrap items-baseline justify-between gap-2 px-1 pb-1">
                        <span className="text-xs font-semibold tracking-wide text-fg-muted uppercase">{c.name}</span>
                        <button type="button" className="text-xs text-accent underline underline-offset-2" onClick={() => toggleChapter(ids)}>
                          {allTicked ? "Untick chapter" : "Tick whole chapter"}
                        </button>
                      </div>
                    )}
                    <div className="grid gap-1 sm:grid-cols-2">
                      {c.items.map((t) => (
                        <label key={t.id} className="flex items-start gap-2 rounded px-1 py-0.5 text-sm hover:bg-surface-muted">
                          <input
                            type="checkbox"
                            checked={selected.has(t.id)}
                            onChange={() => toggle(t.id)}
                            className="mt-0.5 h-4 w-4 accent-[var(--accent)]"
                          />
                          <span>{t.name}</span>
                        </label>
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
          </>
        )}
      </fieldset>

      <div className="grid gap-5 sm:grid-cols-[8rem_1fr]">
        <div>
          <label htmlFor={sizeId} className="mb-1 block text-sm font-medium">
            How many questions?
          </label>
          <input
            id={sizeId}
            type="number"
            inputMode="numeric"
            min={1}
            max={30}
            value={size}
            onChange={(e) => setSize(e.target.value)}
            aria-invalid={!sizeOk}
            aria-describedby={`${sizeId}-hint`}
            className={inputClass}
          />
          <p id={`${sizeId}-hint`} className={`mt-1 text-xs ${sizeOk ? "text-fg-muted" : "text-danger"}`}>
            From 1 to 30.
          </p>
        </div>
        <fieldset>
          <legend className="mb-1 text-sm font-medium">Where should questions come from?</legend>
          <div className="space-y-1.5">
            {MODES.map((m) => (
              <label key={m.value} className="flex items-start gap-2 text-sm">
                <input
                  type="radio"
                  name="quiz-mode"
                  value={m.value}
                  checked={mode === m.value}
                  onChange={() => setMode(m.value)}
                  className="mt-0.5 h-4 w-4 accent-[var(--accent)]"
                />
                <span>
                  <span className="font-medium">{m.label}</span>
                  <span className="block text-xs text-fg-muted">{m.hint}</span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>
      </div>

      {error && <ErrorMessage>{error}</ErrorMessage>}
      <Button type="submit" variant="primary" disabled={busy || disabled || !sizeOk}>
        {busy ? "Building…" : "Start quiz"}
      </Button>
    </form>
  );
}

function PastQuizzes({ courseId, base }: { courseId: string; base: string }) {
  const quizzes = useResource<QuizSummary[]>(`quizzes:${courseId}`, (signal) => api.listQuizzes(courseId, { signal }));
  if (!quizzes.data || quizzes.data.length === 0) {
    return quizzes.error && !quizzes.data ? (
      <ErrorMessage onRetry={quizzes.reload}>{errorMessage(quizzes.error, "Couldn't load earlier quizzes.")}</ErrorMessage>
    ) : null;
  }
  return (
    <section aria-labelledby="earlier-heading">
      <h3 id="earlier-heading" className="text-sm font-semibold tracking-wide text-fg-muted uppercase">
        Earlier quizzes
      </h3>
      <ul className="mt-2 divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
        {quizzes.data.map((q) => {
          const done = q.item_count > 0 && q.answered >= q.item_count;
          return (
            <li key={q.id} data-quiz={q.id}>
              <Link
                href={`${base}?quiz=${q.id}`}
                className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 px-4 py-3 hover:bg-surface-muted"
              >
                <span className="text-sm">
                  <span className="font-medium">{MODE_LABEL[q.mode]}</span>
                  <span className="text-fg-muted"> · {formatDate(q.created_at)}</span>
                </span>
                <span className="text-sm text-fg-muted tabular-nums">
                  {q.status === "building"
                    ? "Building…"
                    : q.status === "failed"
                      ? "Failed"
                      : `${q.answered} of ${q.item_count} answered${q.mean_credit !== null ? ` · ${creditPercent(q.mean_credit)}` : ""}`}
                  <span className="ml-3 text-accent">{done ? "Results" : q.status === "ready" ? "Continue" : "Open"}</span>
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

// ---------------------------------------------------------------------------------------------

/** What is shown after an answer: from a fresh grade, or rebuilt from the saved attempt. */
interface Shown {
  answer: string;
  credit: number;
  method: "numeric" | "rubric" | "empty";
  feedback: string;
  referenceAnswer: string | null;
  finalAnswer: string | null;
  knowledge: KnowledgeChange[];
  mistakeCard: boolean;
}

function shownFromItem(item: QuizItem): Shown | null {
  const last = item.attempts[item.attempts.length - 1];
  if (!last) return null;
  return {
    answer: last.answer,
    credit: last.credit,
    method: last.method,
    feedback: last.feedback,
    referenceAnswer: item.reference_answer,
    finalAnswer: item.final_answer,
    knowledge: [],
    mistakeCard: false,
  };
}

function shownFromResult(r: AttemptResult): Shown {
  return {
    answer: r.attempt.answer,
    credit: r.attempt.credit,
    method: r.attempt.method,
    feedback: r.attempt.feedback,
    referenceAnswer: r.reference_answer,
    finalAnswer: r.final_answer,
    knowledge: r.knowledge,
    mistakeCard: r.mistake_card !== null,
  };
}

const LEVEL_TONE: Record<CreditLevel, BadgeTone> = {
  correct: "success",
  partial: "warning",
  wrong: "danger",
  none: "danger",
};
const LEVEL_MARK: Record<CreditLevel, string> = { correct: "✓", partial: "◐", wrong: "✕", none: "✕" };

function QuizRunner({ quizId, courseId, onExit }: { quizId: string; courseId: string; onExit: () => void }) {
  const [quiz, setQuiz] = useState<Quiz | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);

  // Load the quiz, and follow it while it is still being built.
  useEffect(() => {
    const ctrl = new AbortController();
    pollWithBackoff((signal) => api.getQuiz(quizId, { signal }), {
      isDone: (q) => q.status !== "building",
      onUpdate: (q) => {
        if (!ctrl.signal.aborted) setQuiz(q);
      },
      isRetryableError: (e) => (isApiError(e) ? e.retryable : true),
      signal: ctrl.signal,
      initialMs: 800,
      maxMs: 4000,
    }).catch((e: unknown) => {
      if (ctrl.signal.aborted || e instanceof PollAbortedError) return;
      setLoadError(e);
    });
    return () => ctrl.abort();
  }, [quizId, attempt]);

  const refresh = useCallback(async () => {
    try {
      setQuiz(await api.getQuiz(quizId));
    } catch {
      // The answer was graded; a stale item list is fine until the next load.
    }
  }, [quizId]);

  if (loadError && !quiz) {
    return (
      <div className="space-y-3">
        <ErrorMessage
          onRetry={() => {
            setLoadError(null);
            setAttempt((n) => n + 1);
          }}
        >{errorMessage(loadError, "Couldn't load the quiz.")}</ErrorMessage>
        <Button onClick={onExit}>Back to practice</Button>
      </div>
    );
  }
  if (!quiz) return <Spinner label="Loading the quiz" />;
  if (quiz.status === "building") {
    return (
      <div className="space-y-3" aria-live="polite">
        <p className="text-sm">Building your quiz…</p>
        <ProgressBar label="Building the quiz" value={null} />
        {quiz.notes.length > 0 && <p className="text-xs text-fg-muted">{quiz.notes.join(" ")}</p>}
      </div>
    );
  }
  if (quiz.status === "failed") {
    return (
      <div className="space-y-3">
        <ErrorMessage>{quiz.error ? `The quiz couldn't be built: ${quiz.error}` : "The quiz couldn't be built."}</ErrorMessage>
        <Button onClick={onExit}>Back to practice</Button>
      </div>
    );
  }
  if (quiz.items.length === 0) {
    return (
      <div className="space-y-3">
        <EmptyState title="This quiz has no questions">
          {quiz.notes.length > 0 ? quiz.notes.join(" ") : "There wasn't enough material for the topics you picked."}
        </EmptyState>
        <Button onClick={onExit}>Back to practice</Button>
      </div>
    );
  }

  return <QuizBody key={quiz.id} quiz={quiz} courseId={courseId} refresh={refresh} onExit={onExit} />;
}

/** The ready quiz: starts at the first unanswered question (or the summary when all are answered). */
function QuizBody({
  quiz,
  courseId,
  refresh,
  onExit,
}: {
  quiz: Quiz;
  courseId: string;
  refresh: () => Promise<void>;
  onExit: () => void;
}) {
  const ws = useWorkspace();
  const [idx, setIdx] = useState(() => Math.max(0, nextUnanswered(quiz.items, 0)));
  const [view, setView] = useState<"question" | "summary">(() =>
    nextUnanswered(quiz.items, 0) === -1 && quiz.items.some((i) => i.attempts.length > 0) ? "summary" : "question",
  );
  const [fresh, setFresh] = useState<Map<string, Shown>>(new Map());

  if (view === "summary") {
    return (
      <Summary
        quiz={quiz}
        courseId={courseId}
        onBack={() => {
          setIdx(Math.max(0, nextUnanswered(quiz.items, 0)));
          setView("question");
        }}
        onExit={onExit}
      />
    );
  }

  const item = quiz.items[Math.min(idx, quiz.items.length - 1)];
  return (
    <QuestionView
      key={item.id}
      quiz={quiz}
      item={item}
      index={idx}
      slideIndex={ws.slideIndex}
      shown={fresh.get(item.id) ?? shownFromItem(item)}
      onGraded={(r) => {
        setFresh((prev) => new Map(prev).set(item.id, shownFromResult(r)));
        void refresh();
        ws.usage.reload();
      }}
      onClear={() =>
        setFresh((prev) => {
          const next = new Map(prev);
          next.delete(item.id);
          return next;
        })
      }
      onGo={(i) => setIdx(Math.min(Math.max(0, i), quiz.items.length - 1))}
      onFinish={() => setView("summary")}
    />
  );
}

function QuestionView({
  quiz,
  item,
  index,
  slideIndex,
  shown,
  onGraded,
  onClear,
  onGo,
  onFinish,
}: {
  quiz: Quiz;
  item: QuizItem;
  index: number;
  slideIndex: SlideIndex;
  shown: Shown | null;
  onGraded: (r: AttemptResult) => void;
  onClear: () => void;
  onGo: (i: number) => void;
  onFinish: () => void;
}) {
  const [draft, setDraft] = useState("");
  const [grading, setGrading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const answerId = useId();
  const total = quiz.items.length;
  const last = index === total - 1;
  const othersUnanswered = quiz.items.filter((i) => i.id !== item.id && itemBestCredit(i) === null);
  const allAnswered = shown !== null && othersUnanswered.length === 0;
  const nextIndex = (() => {
    for (let step = 1; step <= total; step++) {
      const i = (index + step) % total;
      if (quiz.items[i].id !== item.id && itemBestCredit(quiz.items[i]) === null) return i;
    }
    return Math.min(index + 1, total - 1);
  })();

  async function submit() {
    if (grading) return;
    setGrading(true);
    setError(null);
    try {
      onGraded(await api.answerQuizItem(quiz.id, item.id, draft));
    } catch (e) {
      setError(errorMessage(e, "Couldn't grade that answer."));
    } finally {
      setGrading(false);
    }
  }

  const links = citationLinks(item.slide_ids, slideIndex);
  const topicNames = item.topic_ids;

  return (
    <div className="space-y-4" data-testid="quiz-question">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-fg-muted" aria-live="polite">
          Question <span className="tabular-nums">{index + 1}</span> of <span className="tabular-nums">{total}</span>
        </p>
        <nav aria-label="Questions" className="flex flex-wrap gap-1">
          {quiz.items.map((q, i) => {
            const best = itemBestCredit(q);
            const level = best === null ? null : creditLevel(best);
            return (
              <button
                key={q.id}
                type="button"
                onClick={() => onGo(i)}
                aria-current={i === index ? "step" : undefined}
                aria-label={`Question ${i + 1}${best === null ? ", not answered" : `, ${CREDIT_LABEL[level!].toLowerCase()}`}`}
                className={`h-7 min-w-7 rounded border px-1 text-xs tabular-nums ${
                  i === index ? "border-accent bg-accent-soft font-medium" : "border-line hover:border-line-strong"
                } ${level === "correct" ? "text-success" : level ? "text-warning" : "text-fg-muted"}`}
              >
                {i + 1}
                {level && <span aria-hidden>{LEVEL_MARK[level]}</span>}
              </button>
            );
          })}
        </nav>
      </div>

      <article className="rounded-lg border border-line bg-surface p-4">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <Badge>{item.source === "past_paper" ? "Past paper" : "New question"}</Badge>
          {item.marks !== null && (
            <Badge>
              {item.marks} {item.marks === 1 ? "mark" : "marks"}
            </Badge>
          )}
          <Badge title="How the answer will be graded">{item.answer_kind === "numeric" ? "Number answer" : "Written answer"}</Badge>
          {topicNames.length > 0 && <span className="sr-only">{topicNames.length} topics</span>}
        </div>
        <div className="text-base whitespace-pre-line">
          <MathText text={item.prompt} />
        </div>

        {!shown || grading ? (
          <div className="mt-4">
            <label htmlFor={answerId} className="mb-1 block text-sm font-medium">
              Your answer
            </label>
            <textarea
              id={answerId}
              value={draft}
              rows={item.answer_kind === "numeric" ? 2 : 6}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                  e.preventDefault();
                  void submit();
                }
              }}
              placeholder={item.answer_kind === "numeric" ? "A number, with units if the question has them" : "Write your answer. Maths can be written like $x^2$."}
              className={inputClass}
              disabled={grading}
            />
            {draft.includes("$") && (
              <p className="mt-1 text-sm text-fg-muted">
                Preview: <MathText text={draft} />
              </p>
            )}
            {error && (
              <div className="mt-2">
                <ErrorMessage onRetry={() => void submit()}>{error}</ErrorMessage>
              </div>
            )}
            <div className="mt-3 flex flex-wrap items-center gap-3">
              <Button variant="primary" onClick={() => void submit()} disabled={grading}>
                {grading ? "Grading…" : "Check answer"}
              </Button>
              <span className="text-xs text-fg-muted">Ctrl+Enter also checks</span>
              {index > 0 && !grading && <Button variant="ghost" onClick={() => onGo(index - 1)}>Previous</Button>}
              {!last && !grading && (
                <Button variant="ghost" onClick={() => onGo(index + 1)}>
                  Skip for now
                </Button>
              )}
            </div>
          </div>
        ) : (
          <ResultPanel
            item={item}
            shown={shown}
            links={links}
            onRetry={() => {
              setDraft(shown.answer);
              onClear();
            }}
          />
        )}
      </article>

      {shown && !grading && (
        <div className="flex flex-wrap items-center gap-3">
          {index > 0 && <Button onClick={() => onGo(index - 1)}>Previous</Button>}
          {last || allAnswered ? (
            <Button variant="primary" onClick={onFinish}>
              See summary
            </Button>
          ) : (
            <Button variant="primary" onClick={() => onGo(nextIndex)}>
              Next question
            </Button>
          )}
          {!last && !allAnswered && (
            <button type="button" onClick={onFinish} className="text-sm text-accent underline underline-offset-2">
              Finish now
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function ResultPanel({
  item,
  shown,
  links,
  onRetry,
}: {
  item: QuizItem;
  shown: Shown;
  links: ReturnType<typeof citationLinks>;
  onRetry: () => void;
}) {
  const level = creditLevel(shown.credit, shown.method);
  const { courseId } = useWorkspace();
  return (
    <div className="mt-4 space-y-3" data-testid="quiz-result" data-level={level}>
      <div className="flex flex-wrap items-center gap-2" role="status">
        <Badge tone={LEVEL_TONE[level]} className="text-sm">
          <span aria-hidden>{LEVEL_MARK[level]}</span>
          {CREDIT_LABEL[level]}
        </Badge>
        <span className="text-sm tabular-nums">
          {creditPercent(shown.credit)} · {marksAwarded(shown.credit, item.marks)}
        </span>
        {shown.method === "rubric" && <span className="text-xs text-fg-muted">Marked by the AI against a rubric</span>}
        {shown.method === "numeric" && <span className="text-xs text-fg-muted">Compared with the final answer</span>}
      </div>

      <div className="rounded-md bg-surface-muted p-3 text-sm">
        <p className="text-xs text-fg-muted">Your answer</p>
        <p className="whitespace-pre-line">{shown.answer.trim() ? <MathText text={shown.answer} /> : <em>(blank)</em>}</p>
      </div>

      {shown.feedback && (
        <div>
          <h4 className="text-sm font-medium">Feedback</h4>
          <p className="mt-0.5 text-sm whitespace-pre-line">
            <MathText text={shown.feedback} />
          </p>
        </div>
      )}

      <div>
        <h4 className="flex flex-wrap items-center gap-2 text-sm font-medium">
          Correct answer <VerdictPill verdict={item.verdict} />
        </h4>
        {shown.finalAnswer && (
          <p className="mt-0.5 text-sm">
            <span className="text-fg-muted">Final answer: </span>
            <span className="font-medium">
              <MathText text={shown.finalAnswer} />
            </span>
          </p>
        )}
        {shown.referenceAnswer ? (
          <p className="mt-1 text-sm whitespace-pre-line">
            <MathText text={shown.referenceAnswer} />
          </p>
        ) : (
          <p className="mt-0.5 text-sm text-fg-muted">No worked answer is available for this question.</p>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="text-fg-muted">From:</span>
        {links.length > 0 ? <SlideChips links={links} label="Slides this question comes from" /> : <span className="text-fg-muted">no slide cited</span>}
      </div>

      {shown.knowledge.length > 0 && (
        <ul aria-label="Change in topic knowledge" className="space-y-0.5 text-xs text-fg-muted">
          {shown.knowledge.map((k) => (
            <li key={k.topic_id}>
              {k.name}: {Math.round(k.p_known_before * 100)}% → {Math.round(k.p_known_after * 100)}% known ({knowledgeDelta(k)})
            </li>
          ))}
        </ul>
      )}
      {shown.mistakeCard && (
        <Notice>
          Added to your{" "}
          <Link href={`/courses/${encodeURIComponent(courseId)}/reviews`} className="text-accent underline underline-offset-2">
            review cards
          </Link>{" "}
          so you see it again soon.
        </Notice>
      )}
      <Button onClick={onRetry}>Try again</Button>
    </div>
  );
}

function Summary({
  quiz,
  courseId,
  onBack,
  onExit,
}: {
  quiz: Quiz;
  courseId: string;
  onBack: () => void;
  onExit: () => void;
}) {
  const ws = useWorkspace();
  const topics = useResource<Topic[]>(`topics:${courseId}:${ws.readyKey}`, (signal) =>
    api.listTopics(courseId, { signal }),
  );
  const names = useMemo(() => new Map((topics.data ?? []).map((t) => [t.id, t.name])), [topics.data]);
  const tally = quizTally(quiz);
  const unanswered = tally.total - tally.answered;
  return (
    <div className="space-y-5" data-testid="quiz-summary">
      <div className="rounded-lg border border-line bg-surface p-4">
        <h3 className="text-base font-semibold">Quiz summary</h3>
        <p className="mt-1 text-3xl font-semibold tabular-nums">
          {creditPercent(tally.meanCredit)}
          <span className="ml-2 text-sm font-normal text-fg-muted">average over {tally.answered} answered</span>
        </p>
        {tally.marksTotal > 0 && (
          <p className="text-sm text-fg-muted tabular-nums">
            {Math.round(tally.marksEarned * 10) / 10} of {tally.marksTotal} marks on the questions you answered or skipped
          </p>
        )}
        <ul className="mt-3 flex flex-wrap gap-2 text-sm" aria-label="Results">
          <li><Badge tone="success">✓ {tally.correct} correct</Badge></li>
          <li><Badge tone="warning">◐ {tally.partial} partly correct</Badge></li>
          <li><Badge tone="danger">✕ {tally.wrong} mostly wrong</Badge></li>
          {unanswered > 0 && <li><Badge>– {unanswered} not answered</Badge></li>}
        </ul>
      </div>

      {tally.byTopic.length > 0 && (
        <section aria-labelledby="by-topic">
          <h3 id="by-topic" className="text-sm font-semibold tracking-wide text-fg-muted uppercase">
            By topic, weakest first
          </h3>
          <ul className="mt-2 space-y-2">
            {tally.byTopic.map((t) => (
              <li key={t.topicId} className="grid grid-cols-[minmax(0,1fr)_3rem] items-center gap-x-3 text-sm sm:grid-cols-[14rem_minmax(0,1fr)_3rem]">
                <span className="truncate">{names.get(t.topicId) ?? "Topic"}</span>
                <span aria-hidden className="hidden h-2.5 overflow-hidden rounded-full bg-surface-muted sm:block">
                  <span className="block h-full bg-accent" style={{ width: creditPercent(t.meanCredit) }} />
                </span>
                <span className="text-right tabular-nums">{creditPercent(t.meanCredit)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section aria-labelledby="by-question">
        <h3 id="by-question" className="text-sm font-semibold tracking-wide text-fg-muted uppercase">
          Questions
        </h3>
        <ol className="mt-2 divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
          {quiz.items.map((q, i) => {
            const best = itemBestCredit(q);
            const level = best === null ? null : creditLevel(best);
            return (
              <li key={q.id} className="flex items-start justify-between gap-3 px-4 py-2.5 text-sm">
                <span className="min-w-0">
                  <span className="mr-2 tabular-nums text-fg-muted">{i + 1}.</span>
                  <span className="line-clamp-2 inline">
                    <MathText text={q.prompt} />
                  </span>
                </span>
                <span className="shrink-0">
                  {level ? (
                    <Badge tone={LEVEL_TONE[level]}>
                      <span aria-hidden>{LEVEL_MARK[level]}</span>
                      {creditPercent(best!)}
                    </Badge>
                  ) : (
                    <Badge>– skipped</Badge>
                  )}
                </span>
              </li>
            );
          })}
        </ol>
      </section>

      <div className="flex flex-wrap items-center gap-3">
        {unanswered > 0 && <Button onClick={onBack}>Answer the rest</Button>}
        <Link
          href={`/courses/${encodeURIComponent(courseId)}/reviews`}
          className="rounded-md border border-line bg-surface px-3 py-1.5 text-sm font-medium hover:border-line-strong hover:bg-surface-muted"
        >
          Go to review cards
        </Link>
        <Button variant="primary" onClick={onExit}>
          New quiz
        </Button>
      </div>
    </div>
  );
}
