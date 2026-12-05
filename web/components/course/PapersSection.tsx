"use client";

import Link from "next/link";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import {
  api,
  errorMessage,
  type Paper,
  type Question,
  type QuestionTopic,
  type Topic,
  type VerifyResult,
} from "@/lib/api";
import { citationLinks, type SlideIndex } from "@/lib/citations";
import {
  EXAM_TYPES,
  answerCounts,
  confidenceBand,
  confidencePercent,
  formFromPaper,
  paperPatch,
  paperTitle,
  questionRows,
  questionsByDocument,
  type PaperForm,
} from "@/lib/papers";
import { useJob } from "@/lib/useJob";
import { useResource } from "@/lib/useResource";
import { Badge, Button, EmptyState, ErrorMessage, Spinner, inputClass } from "@/components/ui";
import { CodeOutputDetails } from "./CodeOutputDetails";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";
import { JobProgress } from "./JobProgress";
import { MathText } from "./MathText";
import { SlideChips } from "./SlideChips";
import { VerifierPill } from "./VerifierPill";

/** After a paper is ready, segmentation runs as a job: look again this many times. */
const SEGMENT_CHECKS = 12;

export function PapersSection() {
  const ws = useWorkspace();
  const { courseId, access, slideIndex, docs } = ws;

  const pastDocs = useMemo(() => (docs.data ?? []).filter((d) => d.kind === "past_paper"), [docs.data]);
  const pastKey = pastDocs.map((d) => `${d.id}:${d.status}`).join(",");

  const papers = useResource<Paper[]>(`papers:${courseId}:${pastKey}`, (signal) =>
    api.listPapers(courseId, { signal }),
  );
  const segKey = (papers.data ?? []).map((p) => `${p.document_id}:${p.segmented_at ?? ""}`).join(",");
  const questions = useResource<Question[]>(papers.data ? `questions:${courseId}:${segKey}` : null, (signal) =>
    api.listCourseQuestions(courseId, { signal }),
  );
  const topics = useResource<Topic[]>(`topics:${courseId}:${ws.readyKey}`, (signal) =>
    api.listTopics(courseId, { signal }),
  );
  const { reload: reloadPapers } = papers;
  const { reload: reloadQuestions } = questions;

  const readyPaperDocs = pastDocs.filter((d) => d.status === "ready").length;
  const segmented = (papers.data ?? []).filter((p) => p.segmented_at).length;
  const waitingForSegmentation = readyPaperDocs > segmented;
  const [checks, setChecks] = useState(0);
  useEffect(() => {
    if (!waitingForSegmentation || checks >= SEGMENT_CHECKS) return;
    const t = window.setTimeout(
      () => {
        setChecks((n) => n + 1);
        reloadPapers();
      },
      Math.min(8000, 1500 * 1.4 ** checks),
    );
    return () => window.clearTimeout(t);
  }, [waitingForSegmentation, checks, reloadPapers]);

  const [replaceAnswers, setReplaceAnswers] = useState(false);
  const forceRef = useRef(false);
  useEffect(() => {
    forceRef.current = replaceAnswers;
  }, [replaceAnswers]);

  const mapRunner = useJob({
    storageKey: `lemma:job:map:${courseId}`,
    start: () => api.mapQuestions(courseId),
    onDone: () => {
      reloadQuestions();
      ws.usage.reload();
    },
  });
  const answerRunner = useJob({
    storageKey: `lemma:job:answers:${courseId}`,
    start: () => api.generateAnswers(courseId, { force: forceRef.current }),
    onDone: () => {
      reloadQuestions();
      ws.usage.reload();
    },
  });

  const byDoc = useMemo(() => questionsByDocument(questions.data ?? []), [questions.data]);
  const allQuestions = questions.data ?? [];
  const counts = answerCounts(allQuestions);
  const busy = mapRunner.active || answerRunner.active;

  function replaceQuestion(updated: Question) {
    questions.mutate((prev) => prev?.map((q) => (q.id === updated.id ? { ...q, ...updated } : q)));
  }

  const loadError = papers.error && !papers.data;

  return (
    <div className="space-y-6">
      <SectionHeader
        title="Past papers"
        description="Every question from your old exams, with the topic it tests and a worked answer written from your slides. Answers with numbers are double-checked by recalculating them."
        actions={
          !access.readOnly &&
          (papers.data?.length ?? 0) > 0 && (
            <>
              <Button onClick={() => void mapRunner.start()} disabled={busy || allQuestions.length === 0}>
                {mapRunner.active ? "Matching…" : "Re-match topics"}
              </Button>
              <Button
                variant="primary"
                onClick={() => void answerRunner.start()}
                disabled={busy || counts.leaves === 0}
              >
                {answerRunner.active
                  ? "Writing answers…"
                  : replaceAnswers
                    ? "Regenerate all answers"
                    : counts.answered > 0
                      ? "Generate missing answers"
                      : "Generate answers"}
              </Button>
            </>
          )
        }
      />

      {!access.readOnly && counts.leaves > 0 && (
        <label className="flex w-fit items-center gap-2 text-sm text-fg-muted">
          <input
            type="checkbox"
            checked={replaceAnswers}
            onChange={(e) => setReplaceAnswers(e.target.checked)}
            className="h-4 w-4 accent-[var(--accent)]"
          />
          Replace answers that already exist
        </label>
      )}

      <JobProgress runner={mapRunner} label="Matching questions to topics" readOnly={access.readOnly} />
      <JobProgress runner={answerRunner} label="Writing worked answers" readOnly={access.readOnly} />

      <CheckAnswerCard courseId={courseId} />

      {loadError ? (
        <ErrorMessage onRetry={papers.reload}>{errorMessage(papers.error, "Couldn't load past papers.")}</ErrorMessage>
      ) : !papers.data || (docs.loading && !docs.data) ? (
        <Spinner label="Loading past papers" />
      ) : papers.data.length === 0 ? (
        <EmptyState title="No past papers yet">
          <Link href={`/courses/${encodeURIComponent(courseId)}#add-files`} className="text-accent underline underline-offset-2">
            Add an old exam paper
          </Link>{" "}
          on the Files page. Its questions will show up here, each with the topic it tests and a worked answer.
        </EmptyState>
      ) : (
        <>
          {questions.error && !questions.data && (
            <ErrorMessage onRetry={questions.reload}>
              {errorMessage(questions.error, "Couldn't load questions.")}
            </ErrorMessage>
          )}
          {waitingForSegmentation && (
            <p className="text-sm text-fg-muted" role="status">
              {checks < SEGMENT_CHECKS
                ? "Splitting papers into questions…"
                : "Some papers have not been split into questions yet. Use “Re-split questions” on a paper."}
            </p>
          )}
          <ul className="space-y-4" aria-label="Past papers">
            {papers.data.map((p, i) => (
              <PaperCard
                key={p.document_id}
                paper={p}
                questions={byDoc.get(p.document_id) ?? []}
                topics={topics.data ?? []}
                slideIndex={slideIndex}
                readOnly={access.readOnly}
                defaultOpen={papers.data!.length <= 2 || i === 0}
                onPaper={(next) => papers.mutate((prev) => prev?.map((x) => (x.document_id === next.document_id ? next : x)))}
                onQuestion={replaceQuestion}
                onReload={() => {
                  reloadPapers();
                  reloadQuestions();
                }}
                onQuestionsReload={reloadQuestions}
              />
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

function PaperCard({
  paper,
  questions,
  topics,
  slideIndex,
  readOnly,
  defaultOpen,
  onPaper,
  onQuestion,
  onReload,
  onQuestionsReload,
}: {
  paper: Paper;
  questions: Question[];
  topics: Topic[];
  slideIndex: SlideIndex;
  readOnly: boolean;
  defaultOpen: boolean;
  onPaper: (p: Paper) => void;
  onQuestion: (q: Question) => void;
  onReload: () => void;
  onQuestionsReload: () => void;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const [editing, setEditing] = useState(false);
  const bodyId = useId();
  const rows = useMemo(() => questionRows(questions), [questions]);
  const { leaves, answered } = answerCounts(questions);

  const segment = useJob({
    storageKey: `lemma:job:segment:${paper.document_id}`,
    start: () => api.segmentPaper(paper.document_id),
    onDone: onReload,
  });

  return (
    <li
      data-paper={paper.document_id}
      className="rounded-lg border border-line bg-surface"
    >
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2 px-4 py-3">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setOpen((v) => !v)}
          className="min-w-0 basis-full text-left sm:basis-0 sm:flex-1"
        >
          <span className="flex items-baseline gap-2">
            <span aria-hidden className="text-fg-muted">
              {open ? "▾" : "▸"}
            </span>
            <span className="font-medium">{paperTitle(paper)}</span>
            {paper.edited && <Badge tone="accent">Edited by you</Badge>}
          </span>
          <span className="mt-0.5 block pl-5 text-sm text-fg-muted">
            {paper.filename} · {paper.question_count} {paper.question_count === 1 ? "question" : "questions"}
            {leaves > 0 && ` · ${answered} of ${leaves} answered`}
            {paper.segmenter === "heuristic" && " · split by pattern matching"}
          </span>
        </button>
        {!readOnly && (
          <div className="flex shrink-0 flex-wrap gap-2">
            <Button onClick={() => setEditing((v) => !v)} aria-expanded={editing}>
              {editing ? "Close details" : "Edit details"}
            </Button>
            <Button onClick={() => void segment.start()} disabled={segment.active}>
              {segment.active ? "Splitting…" : "Re-split questions"}
            </Button>
          </div>
        )}
      </div>

      {editing && !readOnly && (
        <PaperDetailsForm
          paper={paper}
          onSaved={(p) => {
            onPaper(p);
            setEditing(false);
          }}
          onCancel={() => setEditing(false)}
        />
      )}

      <div className="px-4 pb-3 empty:hidden">
        <JobProgress runner={segment} label="Splitting into questions" readOnly={readOnly} />
      </div>

      <div id={bodyId} hidden={!open}>
        {open &&
          (rows.length === 0 ? (
            <p className="border-t border-line px-4 py-4 text-sm text-fg-muted">
              No questions found yet.
              {paper.segmented_at ? " The splitter found none in this paper." : ""}
            </p>
          ) : (
            <ol className="divide-y divide-line border-t border-line" aria-label={`Questions in ${paperTitle(paper)}`}>
              {rows.map(({ question, depth }) => (
                <QuestionItem
                  key={question.id}
                  q={question}
                  depth={depth}
                  topics={topics}
                  slideIndex={slideIndex}
                  readOnly={readOnly}
                  onChange={onQuestion}
                  onAnswerDone={onQuestionsReload}
                />
              ))}
            </ol>
          ))}
      </div>
    </li>
  );
}

function PaperDetailsForm({
  paper,
  onSaved,
  onCancel,
}: {
  paper: Paper;
  onSaved: (p: Paper) => void;
  onCancel: () => void;
}) {
  const [form, setForm] = useState<PaperForm>(() => formFromPaper(paper));
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const id = useId();

  async function save(e: React.FormEvent) {
    e.preventDefault();
    const parsed = paperPatch(form);
    if (!parsed.ok) {
      setError(parsed.error);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      onSaved(await api.updatePaper(paper.document_id, parsed.patch));
    } catch (err) {
      setError(errorMessage(err, "Couldn't save the details."));
    } finally {
      setSaving(false);
    }
  }

  return (
    <form
      onSubmit={save}
      aria-label={`Details of ${paper.filename}`}
      className="mx-4 mb-3 grid gap-3 rounded-md bg-surface-muted p-3 sm:grid-cols-[6rem_1fr_9rem_auto] sm:items-end"
    >
      <div>
        <label htmlFor={`${id}-year`} className="mb-1 block text-xs text-fg-muted">
          Year
        </label>
        <input
          id={`${id}-year`}
          inputMode="numeric"
          maxLength={4}
          value={form.year}
          onChange={(e) => setForm({ ...form, year: e.target.value.replace(/\D/g, "") })}
          className={inputClass}
        />
      </div>
      <div>
        <label htmlFor={`${id}-term`} className="mb-1 block text-xs text-fg-muted">
          Term (for example Spring)
        </label>
        <input
          id={`${id}-term`}
          value={form.term}
          maxLength={32}
          onChange={(e) => setForm({ ...form, term: e.target.value })}
          className={inputClass}
        />
      </div>
      <div>
        <label htmlFor={`${id}-type`} className="mb-1 block text-xs text-fg-muted">
          Exam type
        </label>
        <select
          id={`${id}-type`}
          value={form.examType}
          onChange={(e) => setForm({ ...form, examType: e.target.value as PaperForm["examType"] })}
          className={inputClass}
        >
          <option value="">Not set</option>
          {EXAM_TYPES.map((t) => (
            <option key={t.value} value={t.value}>
              {t.label}
            </option>
          ))}
        </select>
      </div>
      <div className="flex gap-2">
        <Button type="submit" variant="primary" disabled={saving}>
          {saving ? "Saving…" : "Save"}
        </Button>
        <Button onClick={onCancel}>Cancel</Button>
      </div>
      {error && (
        <p role="alert" className="text-sm text-danger sm:col-span-4">
          {error}
        </p>
      )}
      <p className="text-xs text-fg-muted sm:col-span-4">
        The year, term and type decide the order of papers in Trends. Your edits are kept when questions are re-split.
      </p>
    </form>
  );
}

function TopicChip({ topic }: { topic: QuestionTopic }) {
  const band = confidenceBand(topic.confidence);
  const manual = topic.source === "manual";
  return (
    <li
      data-topic-chip={topic.topic_id}
      title={manual ? "Chosen by you" : `Automatic mapping, ${band} confidence`}
      className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs ${
        manual
          ? "border-accent bg-accent-soft text-fg"
          : band === "low"
            ? "border-dashed border-line-strong text-fg-muted"
            : "border-line-strong bg-surface text-fg"
      }`}
    >
      <span>{topic.name}</span>
      {manual ? (
        <span className="text-accent">you</span>
      ) : (
        <span className="tabular-nums text-fg-muted">
          <span className="sr-only">confidence </span>
          {confidencePercent(topic.confidence)}
        </span>
      )}
    </li>
  );
}

function QuestionItem({
  q,
  depth,
  topics,
  slideIndex,
  readOnly,
  onChange,
  onAnswerDone,
}: {
  q: Question;
  depth: number;
  topics: Topic[];
  slideIndex: SlideIndex;
  readOnly: boolean;
  onChange: (q: Question) => void;
  onAnswerDone: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [showAnswer, setShowAnswer] = useState(false);
  const [picking, setPicking] = useState(false);
  const answerId = useId();

  const regenerate = useJob({
    storageKey: `lemma:job:answer:${q.id}`,
    start: () => api.regenerateAnswer(q.id),
    onDone: onAnswerDone,
  });

  const long = q.text.length > 280 || q.text.split("\n").length > 4;
  const indent = Math.min(depth, 3) * 1.25;

  return (
    <li
      data-question={q.id}
      data-label={q.label}
      className="px-4 py-3"
      style={{ paddingLeft: `calc(1rem + ${indent}rem)` }}
    >
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h4 className="font-medium tabular-nums">{q.label}</h4>
        {q.marks !== null && (
          <Badge>
            {q.marks} {q.marks === 1 ? "mark" : "marks"}
          </Badge>
        )}
        {q.has_figure && <Badge tone="warning">Has a figure: see the PDF</Badge>}
        {!q.is_leaf && <span className="text-xs text-fg-muted">Shared question text</span>}
        <Link
          href={`/documents/${encodeURIComponent(q.document_id)}`}
          className="ml-auto text-xs text-fg-muted hover:text-fg"
        >
          Page {q.page}
        </Link>
      </div>

      <div className={`mt-1 text-sm whitespace-pre-line ${expanded || !long ? "" : "line-clamp-3"}`}>
        {q.text ? <MathText text={q.text} /> : <span className="text-fg-muted">(no text found)</span>}
      </div>
      {long && (
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          className="mt-0.5 text-xs text-accent underline underline-offset-2"
        >
          {expanded ? "Show less" : "Show more"}
        </button>
      )}

      {q.is_leaf && (
        <div className="mt-2 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            {q.topics.length > 0 ? (
              <ul aria-label={`Topics of question ${q.label}`} className="flex flex-wrap gap-1.5">
                {q.topics.map((t) => (
                  <TopicChip key={t.topic_id} topic={t} />
                ))}
              </ul>
            ) : (
              <span className="text-xs text-fg-muted">No topic mapped</span>
            )}
            {!readOnly && topics.length > 0 && (
              <button
                type="button"
                onClick={() => setPicking((v) => !v)}
                aria-expanded={picking}
                className="text-xs text-accent underline underline-offset-2"
              >
                {picking ? "Close" : "Change topics"}
              </button>
            )}
          </div>
          {q.topic_source === "manual" && q.auto_topics.length > 0 && !picking && (
            <p className="text-xs text-fg-muted">
              Automatic mapping would be:{" "}
              {q.auto_topics.map((t) => `${t.name} ${confidencePercent(t.confidence)}`).join(", ")}
            </p>
          )}
          {picking && (
            <TopicPicker
              question={q}
              topics={topics}
              onSaved={(updated) => {
                onChange(updated);
                setPicking(false);
              }}
              onCancel={() => setPicking(false)}
            />
          )}

          <div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                aria-expanded={showAnswer}
                aria-controls={answerId}
                onClick={() => setShowAnswer((v) => !v)}
                className="text-sm text-accent underline underline-offset-2"
              >
                {showAnswer ? "Hide answer" : q.answer ? "Show answer" : "Answer"}
              </button>
              {q.answer ? (
                <VerifierPill answer={q.answer} showDetail={false} />
              ) : (
                <span className="text-xs text-fg-muted">No answer yet</span>
              )}
            </div>
            <div id={answerId} hidden={!showAnswer}>
              {showAnswer && (
                <AnswerBlock
                  q={q}
                  slideIndex={slideIndex}
                  readOnly={readOnly}
                  regenerate={regenerate}
                />
              )}
            </div>
          </div>
        </div>
      )}
    </li>
  );
}

function AnswerBlock({
  q,
  slideIndex,
  readOnly,
  regenerate,
}: {
  q: Question;
  slideIndex: SlideIndex;
  readOnly: boolean;
  regenerate: ReturnType<typeof useJob>;
}) {
  const a = q.answer;
  const links = a ? citationLinks(a.slide_ids, slideIndex) : [];
  return (
    <div className="mt-2 space-y-2 rounded-md bg-surface-muted p-3 text-sm">
      {a ? (
        <>
          <div className="whitespace-pre-line">
            <MathText text={a.answer} />
          </div>
          {a.final_answer && (
            <p>
              <span className="font-medium">Final answer: </span>
              <MathText text={a.final_answer} />
            </p>
          )}
          <VerifierPill answer={a} />
          {a.corrected_answer && (
            <p className="text-xs text-fg-muted">
              Quizzes grade against the re-computed value ({a.corrected_answer}), not the written answer.
            </p>
          )}
          <CodeOutputDetails
            program={a.program}
            output={a.output}
            method={a.method}
            attempts={a.attempts}
          />
          {links.length > 0 ? (
            <p className="flex flex-wrap items-center gap-1.5">
              <span className="text-xs text-fg-muted">From:</span>
              <SlideChips links={links} label={`Slides cited by the answer to ${q.label}`} />
            </p>
          ) : (
            <p className="text-xs text-fg-muted">No slide cited.</p>
          )}
        </>
      ) : (
        <p className="text-fg-muted">This question has no reference answer yet.</p>
      )}
      <JobProgress runner={regenerate} label="Writing the answer" readOnly={readOnly} />
      {!readOnly && (
        <Button onClick={() => void regenerate.start()} disabled={regenerate.active}>
          {regenerate.active ? "Writing…" : a ? "Regenerate answer" : "Generate answer"}
        </Button>
      )}
    </div>
  );
}

interface CuratedExample {
  id: string;
  label: string;
  question: string;
  answer: string;
}

const CURATED_VERIFY_EXAMPLES: CuratedExample[] = [
  {
    id: "wrong-fraction",
    label: "Quiz 1 '09 1(e) · Catch error",
    question:
      "A well-shuffled deck of 52 cards is dealt evenly to two players (26 cards each). What is the probability that player 1 gets all the aces?",
    answer: "299/20825",
  },
  {
    id: "verified-coin",
    label: "Quiz 1 '09 1(d) · Verified fraction",
    question:
      'For a biased coin, the probability of "heads" is 1/3. Let h be the number of heads in five independent coin tosses. What is the probability P(first toss is a head | h = 1 or h = 5)?',
    answer: "17/81",
  },
  {
    id: "verified-apples",
    label: "Quiz 1 '09 B.2(c) · Verified exact",
    question:
      "Suppose that Bob picks 20 apples independently and uniformly. Suppose that Bob picked exactly 10 gala apples. What is the probability that the first 10 apples that Bob picked were all gala?",
    answer: "1/184756",
  },
];

function CheckAnswerCard({ courseId }: { courseId: string }) {
  const qId = useId();
  const aId = useId();
  const [question, setQuestion] = useState(CURATED_VERIFY_EXAMPLES[0].question);
  const [answer, setAnswer] = useState(CURATED_VERIFY_EXAMPLES[0].answer);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<VerifyResult | null>(null);

  async function runCheck(qText: string, aText: string) {
    const qTrim = qText.trim();
    const aTrim = aText.trim();
    if (!qTrim || !aTrim) {
      setError("Enter both a question and a candidate answer.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setResult(await api.verifyAnswer(courseId, { question: qTrim, answer: aTrim }));
    } catch (err) {
      setError(errorMessage(err, "Couldn't run the verifier."));
    } finally {
      setBusy(false);
    }
  }

  function submit(e: React.FormEvent) {
    e.preventDefault();
    void runCheck(question, answer);
  }

  return (
    <section
      aria-labelledby="check-answer-heading"
      data-testid="check-answer-card"
      className="rounded-lg border border-line bg-surface p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 id="check-answer-heading" className="text-base font-semibold">
            Check my answer
          </h3>
          <p className="mt-0.5 text-sm text-fg-muted">
            Paste any question and candidate answer. Lemma writes independent Python code without seeing your answer and
            checks whether the numbers match.
          </p>
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-1.5">
        <span className="text-xs text-fg-muted">Examples:</span>
        {CURATED_VERIFY_EXAMPLES.map((ex) => (
          <button
            key={ex.id}
            type="button"
            disabled={busy}
            onClick={() => {
              setQuestion(ex.question);
              setAnswer(ex.answer);
              void runCheck(ex.question, ex.answer);
            }}
            className="rounded-md border border-line bg-surface-muted/60 px-2.5 py-1 text-xs font-medium text-fg hover:border-accent hover:bg-accent-soft disabled:opacity-50"
          >
            {ex.label}
          </button>
        ))}
      </div>

      <form onSubmit={submit} className="mt-3 space-y-3" noValidate>
        <div>
          <label htmlFor={qId} className="mb-1 block text-xs font-medium text-fg-muted">
            Question
          </label>
          <textarea
            id={qId}
            rows={2}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            className={`${inputClass} resize-y`}
            placeholder="Paste an exam question with numerical values…"
          />
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-48 flex-1">
            <label htmlFor={aId} className="mb-1 block text-xs font-medium text-fg-muted">
              Candidate answer
            </label>
            <input
              id={aId}
              value={answer}
              onChange={(e) => setAnswer(e.target.value)}
              className={inputClass}
              placeholder="e.g. 299/20825 or 0.5"
            />
          </div>
          <Button type="submit" variant="primary" disabled={busy}>
            {busy ? "Verifying in Python…" : "Check answer"}
          </Button>
        </div>
      </form>

      {busy && (
        <div className="mt-3">
          <Spinner label="Writing verification code and running it in the sandbox" />
        </div>
      )}

      {error && (
        <div className="mt-3">
          <ErrorMessage onRetry={() => void runCheck(question, answer)}>{error}</ErrorMessage>
        </div>
      )}

      {result && !busy && (
        <div className="mt-4 space-y-2.5 rounded-md border border-line bg-surface-muted p-3 text-sm" role="status">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <VerifierPill
              showDetail={false}
              answer={{
                verdict: result.verdict,
                verifier_enabled: true,
                verifier_reason: result.reason,
                computed: result.computed,
                corrected_answer: result.corrected_answer,
                final_answer: answer,
              }}
            />
            {result.duration_ms !== null && (
              <span className="text-xs text-fg-muted tabular-nums">
                {(result.duration_ms / 1000).toFixed(2)}s
              </span>
            )}
          </div>
          <dl className="grid max-w-md grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
            <dt className="text-fg-muted">Candidate</dt>
            <dd className="font-mono">{answer.trim()}</dd>
            {result.computed && (
              <>
                <dt className="text-fg-muted">Reference value</dt>
                <dd className="font-mono font-semibold">{result.computed}</dd>
              </>
            )}
          </dl>
          {result.reason && <p className="text-xs text-fg-muted">{result.reason}</p>}
          <CodeOutputDetails
            program={result.program}
            output={result.output}
            method={result.method}
            attempts={result.attempts}
          />
        </div>
      )}
    </section>
  );
}

function TopicPicker({
  question,
  topics,
  onSaved,
  onCancel,
}: {
  question: Question;
  topics: Topic[];
  onSaved: (q: Question) => void;
  onCancel: () => void;
}) {
  const [selected, setSelected] = useState<Set<string>>(() => new Set(question.topics.map((t) => t.topic_id)));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const legend = useId();

  async function save(ids: string[]) {
    setSaving(true);
    setError(null);
    try {
      onSaved(await api.setQuestionTopics(question.id, ids));
    } catch (e) {
      setError(errorMessage(e, "Couldn't save the topics."));
    } finally {
      setSaving(false);
    }
  }

  return (
    <fieldset aria-labelledby={legend} className="rounded-md bg-surface-muted p-3">
      <legend id={legend} className="sr-only">
        Topics for question {question.label}
      </legend>
      <p className="mb-2 text-xs text-fg-muted">
        Pick up to 10 topics. Your choice replaces the automatic mapping for this question.
      </p>
      <div className="grid max-h-56 gap-1 overflow-y-auto sm:grid-cols-2">
        {topics.map((t) => {
          const on = selected.has(t.id);
          return (
            <label key={t.id} className="flex items-start gap-2 rounded px-1 py-0.5 text-sm hover:bg-surface">
              <input
                type="checkbox"
                checked={on}
                disabled={!on && selected.size >= 10}
                onChange={() =>
                  setSelected((prev) => {
                    const next = new Set(prev);
                    if (on) next.delete(t.id);
                    else next.add(t.id);
                    return next;
                  })
                }
                className="mt-0.5 h-4 w-4 accent-[var(--accent)]"
              />
              <span>{t.name}</span>
            </label>
          );
        })}
      </div>
      {error && (
        <p role="alert" className="mt-2 text-sm text-danger">
          {error}
        </p>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        <Button variant="primary" disabled={saving || selected.size === 0} onClick={() => void save([...selected])}>
          {saving ? "Saving…" : "Save topics"}
        </Button>
        {question.topic_source === "manual" && (
          <Button disabled={saving} onClick={() => void save([])}>
            Use automatic mapping
          </Button>
        )}
        <Button onClick={onCancel}>Cancel</Button>
      </div>
    </fieldset>
  );
}
