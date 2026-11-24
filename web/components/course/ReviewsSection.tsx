"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorMessage, type Card, type DueCards, type GradeName } from "@/lib/api";
import { useAuth } from "@/lib/auth-state";
import { intervalLabel } from "@/lib/plan";
import { reviewKeyAction } from "@/lib/shortcuts";
import { useResource } from "@/lib/useResource";
import { Button, EmptyState, ErrorMessage, Notice, Spinner } from "@/components/ui";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";
import { MathText } from "./MathText";

const GRADES: { grade: GradeName; label: string; key: string; hint: string }[] = [
  { grade: "again", label: "Again", key: "1", hint: "I didn't remember" },
  { grade: "hard", label: "Hard", key: "2", hint: "I remembered with effort" },
  { grade: "good", label: "Good", key: "3", hint: "I remembered" },
  { grade: "easy", label: "Easy", key: "4", hint: "It was effortless" },
];

const SOURCE_LABEL: Record<string, string> = {
  quiz: "From a quiz mistake",
  note_checker: "From your notes",
  practice: "From practice",
};

export function ReviewsSection() {
  const { courseId } = useWorkspace();
  const auth = useAuth();
  const [session, setSession] = useState(0);
  const due = useResource<DueCards>(`due:${courseId}:${session}`, (signal) =>
    api.getDueCards(courseId, 50, { signal }),
  );

  return (
    <div className="space-y-6">
      <SectionHeader
        title="Review mistakes"
        description="Every question you get wrong in a quiz (or a mistake found in your notes) becomes a card. Each card comes back just before you'd forget it: the better you remember it, the longer until you see it again."
      />
      {auth.status === "anonymous" && <Notice>Sign in to review cards. They are saved to your account.</Notice>}
      {due.error && !due.data ? (
        <ErrorMessage onRetry={due.reload}>{errorMessage(due.error, "Couldn't load your cards.")}</ErrorMessage>
      ) : !due.data ? (
        <Spinner label="Loading cards" />
      ) : (
        <ReviewSession
          key={`${session}:${due.data.now}`}
          data={due.data}
          courseId={courseId}
          onMore={() => setSession((n) => n + 1)}
        />
      )}
    </div>
  );
}

function ReviewSession({ data, courseId, onMore }: { data: DueCards; courseId: string; onMore: () => void }) {
  const [queue, setQueue] = useState<Card[]>(data.cards);
  const [done, setDone] = useState(0);
  const [revealed, setRevealed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [nextDue, setNextDue] = useState<string | null>(data.next_due_at);
  const [lastGrade, setLastGrade] = useState<string>("");
  const card = queue[0];
  const cardRef = useRef<HTMLElement>(null);
  const cardId = card?.id;
  // Keep keyboard focus on the card, so Space and 1-4 work right after navigating here.
  useEffect(() => {
    cardRef.current?.focus({ preventScroll: true });
  }, [cardId]);
  const stateRef = useRef({ revealed, busy });
  useEffect(() => {
    stateRef.current = { revealed, busy };
  });

  const grade = useCallback(
    async (g: GradeName) => {
      if (!card) return;
      setBusy(true);
      setError(null);
      try {
        const result = await api.reviewCard(card.id, g);
        setQueue((q) => q.slice(1));
        setDone((n) => n + 1);
        setRevealed(false);
        setLastGrade(`Marked ${g}. Next review in ${intervalLabel(card.intervals[g])}.`);
        setNextDue((prev) => {
          const due = result.card.due;
          return !prev || due < prev ? due : prev;
        });
      } catch (e) {
        setError(errorMessage(e, "Couldn't save that review."));
      } finally {
        setBusy(false);
      }
    },
    [card],
  );

  // Keyboard: Space/Enter shows the answer, 1-4 grade it.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const action = reviewKeyAction(stateRef.current, e);
      if (!action) return;
      if (action.type === "reveal") {
        e.preventDefault();
        setRevealed(true);
      } else {
        e.preventDefault();
        void grade(action.grade);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [grade]);

  const remaining = queue.length;
  const total = data.due_count;

  return (
    <div className="space-y-4">
      <p className="text-sm" role="status" aria-live="polite" data-testid="due-count">
        <span className="font-medium tabular-nums">{remaining}</span> {remaining === 1 ? "card" : "cards"} due
        {total > data.cards.length && <span className="text-fg-muted"> (showing the first {data.cards.length} of {total})</span>}
        <span className="text-fg-muted">
          {" "}
          · {data.total_cards} in your deck
          {done > 0 ? ` · ${done} reviewed this session` : ""}
        </span>
        <span className="sr-only">{lastGrade}</span>
      </p>

      {!card ? (
        <EmptyState title={done > 0 ? "All done for now" : data.total_cards === 0 ? "No cards yet" : "Nothing is due"}>
          {data.total_cards === 0 ? (
            <>
              Cards are made from questions you get wrong.{" "}
              <Link href={`/courses/${encodeURIComponent(courseId)}/practice`} className="text-accent underline underline-offset-2">
                Take a quiz
              </Link>{" "}
              to start your deck.
            </>
          ) : nextDue ? (
            <>
              The next card is due {formatDue(nextDue)}.
              {total > data.cards.length && (
                <>
                  {" "}
                  <button type="button" onClick={onMore} className="text-accent underline underline-offset-2">
                    Load more due cards
                  </button>
                </>
              )}
            </>
          ) : (
            "You have no cards waiting."
          )}
        </EmptyState>
      ) : (
        <article
          ref={cardRef}
          tabIndex={-1}
          style={{ outline: "none" }}
          className="rounded-lg border border-line bg-surface p-4 outline-none sm:p-6"
          aria-label="Review card"
          data-testid="review-card"
          data-card={card.id}
        >
          <p className="text-xs text-fg-muted">
            {SOURCE_LABEL[card.source] ?? "Card"}
            {card.state.lapses > 0 && ` · forgotten ${card.state.lapses} ${card.state.lapses === 1 ? "time" : "times"}`}
          </p>
          <div className="mt-2 text-lg whitespace-pre-line" data-testid="card-front">
            <MathText text={card.front} />
          </div>

          {revealed ? (
            <div className="mt-4 border-t border-line pt-4">
              <p className="text-xs text-fg-muted">Answer</p>
              <div className="mt-1 whitespace-pre-line" data-testid="card-back">
                <MathText text={card.back} />
              </div>
              {card.document_id && (
                <p className="mt-2 text-xs">
                  <Link href={`/documents/${encodeURIComponent(card.document_id)}`} className="text-accent underline underline-offset-2">
                    Open the source
                  </Link>
                </p>
              )}
              {error && (
                <div className="mt-3">
                  <ErrorMessage>{error}</ErrorMessage>
                </div>
              )}
              <div role="group" aria-label="How well did you remember?" className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
                {GRADES.map((g) => (
                  <button
                    key={g.grade}
                    type="button"
                    disabled={busy}
                    onClick={() => void grade(g.grade)}
                    data-grade={g.grade}
                    title={g.hint}
                    className="flex flex-col items-center rounded-md border border-line-strong bg-surface px-2 py-2 text-sm hover:border-accent hover:bg-accent-soft disabled:opacity-50"
                  >
                    <span className="font-medium">{g.label}</span>
                    <span className="text-xs text-fg-muted tabular-nums">{intervalLabel(card.intervals[g.grade])}</span>
                    <kbd aria-hidden className="mt-1 hidden rounded border border-line px-1 text-[10px] text-fg-muted sm:inline">
                      {g.key}
                    </kbd>
                    <span className="sr-only">Shortcut {g.key}</span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mt-5">
              <Button variant="primary" onClick={() => setRevealed(true)} data-testid="reveal">
                Show answer
              </Button>
              <span className="ml-3 hidden text-xs text-fg-muted sm:inline">or press Space</span>
            </div>
          )}
        </article>
      )}

      <p className="hidden text-xs text-fg-muted sm:block">
        Keyboard: Space shows the answer, then 1 Again, 2 Hard, 3 Good, 4 Easy.
      </p>
    </div>
  );
}

function formatDue(iso: string): string {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "later";
  const diff = Math.round((t - Date.now()) / 1000);
  if (diff <= 60) return "in under a minute";
  return `in ${intervalLabel(diff)}`;
}
