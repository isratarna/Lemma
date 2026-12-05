"use client";

import Link from "next/link";
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import {
  api,
  errorMessage,
  type ExamSettings,
  type Mastery,
  type PlanBlock,
  type PlanDay,
  type StudyPlan,
  type Topic,
  type Triage,
  type TriageEntry,
} from "@/lib/api";
import {
  BLOCK_KIND_LABEL,
  MASTERY_LABEL,
  buildTopicNotesLinks,
  dayLabel,
  formatMinutes,
  gainLabel,
  pointsPerHour,
  masteryBand,
  masteryByPriority,
  percent,
  scoreChange,
  splitTriage,
  triageBudgetLabel,
  uncoveredNames,
  validateExamForm,
  type ExamForm,
} from "@/lib/plan";
import { useAuth } from "@/lib/auth-state";
import { useResource } from "@/lib/useResource";
import { Badge, Button, EmptyState, ErrorMessage, Notice, Spinner, inputClass, segmentedGroup, segmentedItem } from "@/components/ui";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";

type Tab = "plan" | "triage" | "mastery";
const TABS: { id: Tab; label: string }[] = [
  { id: "plan", label: "Day by day" },
  { id: "triage", label: "Short on time" },
  { id: "mastery", label: "My progress" },
];
const QUICK_HOURS = [2, 6, 12, 24] as const;

let zoneCache: string[] | null = null;
function timezoneNames(): string[] {
  if (zoneCache) return zoneCache;
  try {
    zoneCache = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone") ?? [];
  } catch {
    zoneCache = [];
  }
  return zoneCache;
}

function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export function PlanSection({ initialTab = "plan" }: { initialTab?: Tab } = {}) {
  const { courseId, readyKey, decks, slideIndex, access } = useWorkspace();
  const auth = useAuth();
  const [version, setVersion] = useState(0);
  const [tab, setTab] = useState<Tab>(initialTab);
  const plan = useResource<StudyPlan>(`plan:${courseId}:${readyKey}:${version}`, (signal) =>
    api.getPlan(courseId, { signal }),
  );
  const topics = useResource<Topic[]>(`topics:${courseId}:${readyKey}`, (signal) =>
    api.listTopics(courseId, { signal }),
  );
  const topicLinks = useMemo(
    () => buildTopicNotesLinks(courseId, decks, topics.data ?? [], slideIndex),
    [courseId, decks, topics.data, slideIndex],
  );
  const canSave = !access.readOnly && (auth.status === "dev" || auth.status === "signed_in");
  const isTriageMode = initialTab === "triage" && tab === "triage";

  return (
    <div className="space-y-6">
      <SectionHeader
        title={isTriageMode ? "Exam triage" : "Study plan"}
        description={
          isTriageMode
            ? "Short on time before the exam? Set how many hours you have and jump straight to the topics worth the most marks per hour."
            : "Tell Lemma when your exam is and how long you can study each day. You get a plan for every day until then, starting with the topics that are asked most and that you know least."
        }
      />
      {(auth.status === "anonymous" || access.readOnly) && !isTriageMode && (
        <Notice>Sign in to save an exam date and get a custom day-by-day plan. Triage below works right now.</Notice>
      )}

      {tab === "triage" ? (
        <>
          <Tabs tab={tab} onTab={setTab} />
          <div role="tabpanel" id="panel-triage" aria-labelledby="tab-triage">
            <TriageView
              courseId={courseId}
              exam={plan.data?.exam ?? null}
              version={version}
              topicLinks={topicLinks}
            />
          </div>
        </>
      ) : plan.error && !plan.data ? (
        <ErrorMessage onRetry={plan.reload}>{errorMessage(plan.error, "Couldn't load the plan.")}</ErrorMessage>
      ) : !plan.data ? (
        <Spinner label="Loading the plan" />
      ) : (
        <>
          <ExamSettingsForm
            exam={plan.data.exam}
            disabled={!canSave}
            onSaved={() => setVersion((v) => v + 1)}
          />
          <Tabs tab={tab} onTab={setTab} />
          <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
            {tab === "plan" && <PlanView data={plan.data} />}
            {tab === "mastery" && <MasteryView courseId={courseId} version={version} />}
          </div>
        </>
      )}
    </div>
  );
}

function Tabs({ tab, onTab }: { tab: Tab; onTab: (t: Tab) => void }) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  function onKey(e: KeyboardEvent, i: number) {
    let next = i;
    if (e.key === "ArrowRight") next = (i + 1) % TABS.length;
    else if (e.key === "ArrowLeft") next = (i + TABS.length - 1) % TABS.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = TABS.length - 1;
    else return;
    e.preventDefault();
    onTab(TABS[next].id);
    refs.current[TABS[next].id]?.focus();
  }
  return (
    <div role="tablist" aria-label="Plan views" className={segmentedGroup}>
      {TABS.map((t, i) => (
        <button
          key={t.id}
          ref={(el) => {
            refs.current[t.id] = el;
          }}
          role="tab"
          id={`tab-${t.id}`}
          type="button"
          aria-selected={tab === t.id}
          aria-controls={`panel-${t.id}`}
          tabIndex={tab === t.id ? 0 : -1}
          onClick={() => onTab(t.id)}
          onKeyDown={(e) => onKey(e, i)}
          className={segmentedItem(tab === t.id)}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

// -- exam settings -------------------------------------------------------------------------

function ExamSettingsForm({
  exam,
  disabled,
  onSaved,
}: {
  exam: ExamSettings;
  disabled: boolean;
  onSaved: () => void;
}) {
  const [form, setForm] = useState<ExamForm>(() => ({
    date: exam.exam_date ?? "",
    hours: String(exam.hours_per_day),
    timezone: exam.saved ? exam.timezone : browserTimezone(),
  }));
  const [errors, setErrors] = useState<Partial<Record<keyof ExamForm, string>>>({});
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const id = useId();
  const zones = timezoneNames();

  async function save(e: React.FormEvent) {
    e.preventDefault();
    const v = validateExamForm(form, exam.today);
    if (!v.ok) {
      setErrors(v.errors);
      setMessage(null);
      return;
    }
    setErrors({});
    setBusy(true);
    setMessage(null);
    try {
      await api.putExam(exam.course_id, { ...v.input, day_overrides: exam.day_overrides });
      setMessage({ ok: true, text: "Saved. The plan below is updated." });
      onSaved();
    } catch (err) {
      setMessage({ ok: false, text: errorMessage(err, "Couldn't save the exam settings.") });
    } finally {
      setBusy(false);
    }
  }

  const err = (k: keyof ExamForm) => (errors[k] ? `${id}-${k}-err` : undefined);

  return (
    <form onSubmit={save} aria-label="Exam settings" className="rounded-lg border border-line bg-surface p-4">
      <h3 className="text-base font-semibold">Your exam</h3>
      <div className="mt-3 grid gap-3 sm:grid-cols-[11rem_8rem_1fr_auto] sm:items-start">
        <div>
          <label htmlFor={`${id}-date`} className="mb-1 block text-sm font-medium">
            Exam date
          </label>
          <input
            id={`${id}-date`}
            type="date"
            value={form.date}
            min={exam.today}
            onChange={(e) => setForm({ ...form, date: e.target.value })}
            aria-invalid={Boolean(errors.date)}
            aria-describedby={err("date")}
            className={inputClass}
          />
          {errors.date && (
            <p id={`${id}-date-err`} className="mt-1 text-xs text-danger">
              {errors.date}
            </p>
          )}
        </div>
        <div>
          <label htmlFor={`${id}-hours`} className="mb-1 block text-sm font-medium">
            Hours per day
          </label>
          <input
            id={`${id}-hours`}
            inputMode="decimal"
            value={form.hours}
            onChange={(e) => setForm({ ...form, hours: e.target.value })}
            aria-invalid={Boolean(errors.hours)}
            aria-describedby={err("hours")}
            className={inputClass}
          />
          {errors.hours && (
            <p id={`${id}-hours-err`} className="mt-1 text-xs text-danger">
              {errors.hours}
            </p>
          )}
        </div>
        <div>
          <label htmlFor={`${id}-tz`} className="mb-1 block text-sm font-medium">
            Timezone
          </label>
          <input
            id={`${id}-tz`}
            list={`${id}-zones`}
            value={form.timezone}
            onChange={(e) => setForm({ ...form, timezone: e.target.value })}
            aria-invalid={Boolean(errors.timezone)}
            aria-describedby={err("timezone")}
            autoComplete="off"
            className={inputClass}
          />
          <datalist id={`${id}-zones`}>
            {zones.map((z) => (
              <option key={z} value={z} />
            ))}
          </datalist>
          {errors.timezone && (
            <p id={`${id}-timezone-err`} className="mt-1 text-xs text-danger">
              {errors.timezone}
            </p>
          )}
        </div>
        <div className="sm:pt-6">
          <Button type="submit" variant="primary" disabled={busy || disabled}>
            {busy ? "Saving…" : "Save"}
          </Button>
        </div>
      </div>
      <p role="status" aria-live="polite" className={`mt-2 text-sm empty:hidden ${message?.ok === false ? "text-danger" : "text-fg-muted"}`}>
        {message?.text}
      </p>
      {!exam.saved && !message && <p className="mt-2 text-xs text-fg-muted">Nothing saved yet: 2 hours a day, no date.</p>}
    </form>
  );
}

// -- day by day --------------------------------------------------------------------------------

function PlanView({ data }: { data: StudyPlan }) {
  const { courseId } = useWorkspace();
  const plan = data.plan;
  const topicHref = `/courses/${encodeURIComponent(courseId)}#add-files`;

  if (!plan) {
    return (
      <EmptyState title={data.exam.exam_date ? "No plan to show" : "Set an exam date"}>
        {data.exam.exam_date
          ? "The exam date has passed, or there is nothing to plan."
          : "Pick your exam date above and press Save to get a day-by-day plan."}
        {data.exam.exam_date && data.notes.length > 0 && <span className="mt-2 block">{data.notes.join(" ")}</span>}
      </EmptyState>
    );
  }
  const change = scoreChange(plan.expected_score_before, plan.expected_score_after);
  const uncovered = uncoveredNames(plan, data.inputs);
  // The "no past papers" note is already said in plain words above the list.
  const notes = [...data.notes, ...plan.notes].filter((n) => !(data.papers_used === 0 && /no past papers/i.test(n)));

  return (
    <div className="space-y-5" data-testid="plan">
      <div className="grid gap-3 sm:grid-cols-3">
        <Stat label="Days left" value={data.exam.days_left !== null ? String(data.exam.days_left) : "–"} note={`Exam on ${dayLabel(plan.exam_date, plan.today)}`} />
        <Stat
          label="Expected score"
          value={`${change.before} → ${change.after}`}
          note={`${change.gain} if you follow the plan`}
          testId="score-change"
        />
        <Stat
          label="Study time"
          value={formatMinutes(plan.days.reduce((n, d) => n + d.planned_minutes, 0))}
          note={plan.unused_minutes > 0 ? `${formatMinutes(plan.unused_minutes)} of your budget is unused` : "of your budget"}
        />
      </div>
      <p className="text-xs text-fg-muted">
        The expected score is a rough guess, from how much each topic is worth and how well you know it.{" "}
        {data.papers_used === 0 ? (
          <>
            With no past papers yet, every topic counts the same.{" "}
            <Link href={topicHref} className="text-accent underline underline-offset-2">
              Add past papers
            </Link>{" "}
            for a sharper plan.
          </>
        ) : (
          `How much each topic is worth comes from ${data.papers_used} past ${data.papers_used === 1 ? "paper" : "papers"}.`
        )}
      </p>

      {notes.length > 0 && (
        <Notice>
          <ul className="list-disc space-y-0.5 pl-5">
            {notes.map((n, i) => (
              <li key={i}>{n}</li>
            ))}
          </ul>
        </Notice>
      )}

      {uncovered.length > 0 && (
        <Notice tone="warning">
          <p className="font-medium">Not covered by this plan ({uncovered.length})</p>
          <p className="mt-0.5 text-fg-muted">There isn&apos;t enough time for these topics: {uncovered.join(", ")}.</p>
        </Notice>
      )}
      {plan.unscheduled_reviews > 0 && (
        <p className="text-sm text-fg-muted">{plan.unscheduled_reviews} mistake cards didn&apos;t fit in the plan.</p>
      )}

      <ol className="space-y-3" aria-label="Plan days">
        {plan.days.map((d) => (
          <DayCard key={d.date} day={d} today={plan.today} />
        ))}
      </ol>
    </div>
  );
}

function Stat({ label, value, note, testId }: { label: string; value: string; note?: string; testId?: string }) {
  return (
    <div className="rounded-lg border border-line bg-surface px-4 py-3">
      <p className="text-xs text-fg-muted">{label}</p>
      <p className="text-xl font-semibold tabular-nums" data-testid={testId}>
        {value}
      </p>
      {note && <p className="text-xs text-fg-muted">{note}</p>}
    </div>
  );
}

function DayCard({ day, today }: { day: PlanDay; today: string }) {
  const empty = day.blocks.length === 0;
  return (
    <li data-day={day.date} className="rounded-lg border border-line bg-surface">
      <div className="flex flex-wrap items-baseline justify-between gap-2 px-4 py-2.5">
        <h3 className="font-medium">
          {dayLabel(day.date, today)}
          <span className="ml-2 text-xs font-normal text-fg-muted">{day.date}</span>
        </h3>
        <span className="text-xs text-fg-muted tabular-nums">
          {formatMinutes(day.planned_minutes)} of {formatMinutes(day.capacity_minutes)}
          {day.is_light_day && <Badge className="ml-2">Light day</Badge>}
        </span>
      </div>
      {empty ? (
        <p className="border-t border-line px-4 py-3 text-sm text-fg-muted">Nothing planned: a day off.</p>
      ) : (
        <ul className="divide-y divide-line border-t border-line">
          {day.blocks.map((b, i) => (
            <BlockRow key={`${b.topic_id ?? b.kind}-${i}`} block={b} />
          ))}
        </ul>
      )}
    </li>
  );
}

const KIND_TONE: Record<PlanBlock["kind"], "accent" | "neutral" | "success" | "warning"> = {
  learn: "accent",
  revisit: "warning",
  review: "neutral",
  light_review: "neutral",
};

function BlockRow({ block: b }: { block: PlanBlock }) {
  return (
    <li className="px-4 py-3" data-kind={b.kind}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <Badge tone={KIND_TONE[b.kind]}>{BLOCK_KIND_LABEL[b.kind]}</Badge>
        <span className="font-medium">
          {b.topic_name ?? (b.review_cards > 0 ? `${b.review_cards} mistake ${b.review_cards === 1 ? "card" : "cards"}` : "Review")}
        </span>
        <span className="ml-auto text-sm text-fg-muted tabular-nums">{formatMinutes(b.minutes)}</span>
      </div>
      <p className="mt-1 text-sm text-fg-muted">{b.reason}</p>
    </li>
  );
}

// -- triage ---------------------------------------------------------------------------------------

function TriageView({
  courseId,
  exam,
  version,
  topicLinks,
}: {
  courseId: string;
  exam: ExamSettings | null;
  version: number;
  topicLinks: ReadonlyMap<string, string>;
}) {
  const hasDate = Boolean(exam && exam.exam_date !== null && exam.days_left !== null && exam.days_left >= 0);
  const [hours, setHours] = useState("6");
  const [days, setDays] = useState("");
  const [applied, setApplied] = useState<{ hours?: number; days?: number }>({ hours: 6 });
  const [formError, setFormError] = useState<string | null>(null);
  const [tipOpen, setTipOpen] = useState(false);
  const tipRef = useRef<HTMLDivElement>(null);
  const id = useId();
  const tipId = `${id}-tip`;

  useEffect(() => {
    const el = tipRef.current;
    if (!el) return;
    // Browsers without popover="hint" default to manual; switch to auto so light dismiss works.
    const onBeforeToggle = (e: Event) => {
      const te = e as ToggleEvent;
      if (te.newState === "open" && el.getAttribute("popover") === "hint" && (el as { popover?: string }).popover !== "hint") {
        el.setAttribute("popover", "auto");
      }
    };
    const onToggle = (e: Event) => {
      setTipOpen((e as ToggleEvent).newState === "open");
    };
    el.addEventListener("beforetoggle", onBeforeToggle);
    el.addEventListener("toggle", onToggle);
    return () => {
      el.removeEventListener("beforetoggle", onBeforeToggle);
      el.removeEventListener("toggle", onToggle);
    };
  }, []);

  const triage = useResource<Triage>(
    `triage:${courseId}:${version}:${applied.hours ?? ""}:${applied.days ?? ""}`,
    (signal) => api.getTriage(courseId, applied, { signal }),
  );

  function applyBudget(nextHours: string, nextDays: string) {
    const next: { hours?: number; days?: number } = {};
    if (nextHours.trim()) {
      const h = Number(nextHours.replace(",", "."));
      if (!Number.isFinite(h) || h < 0 || h > 1000) {
        return setFormError("Hours must be a number from 0 to 1000.");
      }
      next.hours = h;
    }
    if (nextDays.trim()) {
      const d = Number(nextDays);
      if (!Number.isInteger(d) || d < 0 || d > 365) {
        return setFormError("Days must be a whole number from 0 to 365.");
      }
      next.days = d;
    }
    setFormError(null);
    setApplied(next);
  }

  function apply(e: React.FormEvent) {
    e.preventDefault();
    applyBudget(hours, days);
  }

  return (
    <div className="space-y-4" data-testid="triage">
      <div className="rounded-lg border border-line bg-surface p-4">
        <form onSubmit={apply} aria-label="Triage budget" className="flex flex-wrap items-end gap-3">
          <div className="flex items-end gap-2">
            <div>
              <label htmlFor={`${id}-hours`} className="mb-1 block text-sm font-medium">
                Exam in
              </label>
              <div className="flex items-center gap-2">
                <input
                  id={`${id}-hours`}
                  inputMode="decimal"
                  value={hours}
                  onChange={(e) => setHours(e.target.value)}
                  placeholder={hasDate ? "from plan" : "6"}
                  className={`${inputClass} w-24 text-base font-semibold tabular-nums`}
                />
                <span className="text-sm font-medium">hours</span>
              </div>
            </div>
          </div>
          <Button type="submit" variant="primary">
            Rank topics
          </Button>
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Quick hour presets">
            {QUICK_HOURS.map((h) => {
              const active = applied.hours === h && applied.days === undefined && !formError;
              return (
                <button
                  key={h}
                  type="button"
                  onClick={() => {
                    setHours(String(h));
                    setDays("");
                    applyBudget(String(h), "");
                  }}
                  className={`rounded-md border px-2.5 py-1.5 text-xs font-medium tabular-nums transition-colors ${
                    active
                      ? "border-accent bg-accent-soft text-accent"
                      : "border-line bg-surface text-fg-muted hover:border-line-strong hover:text-fg"
                  }`}
                >
                  {h}h
                </button>
              );
            })}
          </div>
          <div className="ml-auto w-28">
            <label htmlFor={`${id}-days`} className="mb-1 block text-xs text-fg-muted">
              Days (optional)
            </label>
            <input
              id={`${id}-days`}
              inputMode="numeric"
              value={days}
              onChange={(e) => setDays(e.target.value)}
              placeholder={hasDate && exam?.days_left != null ? String(exam.days_left) : "1"}
              className={`${inputClass} text-sm`}
            />
          </div>
        </form>
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-fg-muted">
          <span>Topics are ordered by marks gained per hour, with a dashed cut-off line where time runs out.</span>
          <span className="relative inline-flex items-center">
            <button
              type="button"
              id={`${id}-tip-btn`}
              aria-label="How priority is calculated"
              aria-expanded={tipOpen}
              style={{ anchorName: "--triage-tip" } as Record<string, string>}
              {...({ popoverTarget: tipId, popoverTargetAction: "toggle", interestFor: tipId } as Record<string, string>)}
              className="inline-flex h-5 w-5 items-center justify-center rounded-full border border-line-strong bg-surface-muted text-[11px] font-semibold text-fg hover:border-accent hover:text-accent"
            >
              ?
            </button>
            <div
              ref={tipRef}
              id={tipId}
              role="tooltip"
              style={{ positionAnchor: "--triage-tip" } as Record<string, string>}
              {...({ popover: "hint" } as Record<string, string>)}
              className="toggletip z-20 max-w-xs rounded-lg border border-line-strong bg-surface p-3 text-xs leading-relaxed text-fg shadow-lg"
            >
              We look at how often each topic shows up on your past exams and how much of it you still need to learn,
              then divide by the time it takes to study. You get the biggest score boost for the hours you have left.
            </div>
          </span>
        </div>
      </div>
      {formError && <p role="alert" className="text-sm text-danger">{formError}</p>}

      {triage.error && !triage.data ? (
        <ErrorMessage onRetry={triage.reload}>{errorMessage(triage.error, "Couldn't rank the topics.")}</ErrorMessage>
      ) : !triage.data ? (
        <Spinner label="Ranking topics" />
      ) : (
        <TriageList data={triage.data} topicLinks={topicLinks} />
      )}
    </div>
  );
}

function TriageList({ data, topicLinks }: { data: Triage; topicLinks: ReadonlyMap<string, string> }) {
  const { above, below } = splitTriage(data);
  if (data.entries.length === 0) {
    return <EmptyState title="Nothing to rank">{data.notes.join(" ") || "There are no topics yet."}</EmptyState>;
  }
  return (
    <div className="space-y-3">
      <p className="text-sm" role="status">
        With <span className="font-medium">{triageBudgetLabel(data)}</span>, study
        the {above.length === 1 ? "first topic" : `first ${above.length} topics`}
        {data.expected_gain > 0 && <> for about {gainLabel(data.expected_gain) ?? "a small gain"} on the exam</>}.
        {data.minutes_per_day !== null && <> That is about {formatMinutes(data.minutes_per_day)} a day.</>}
      </p>
      {data.notes.length > 0 && <p className="text-xs text-fg-muted">{data.notes.join(" ")}</p>}
      <ol className="overflow-hidden rounded-lg border border-line bg-surface" aria-label="Topics ranked by marks per hour">
        {above.map((e) => (
          <TriageRow key={e.item_id} entry={e} notesHref={topicLinks.get(e.topic_id ?? e.item_id)} />
        ))}
        <li role="separator" aria-label="Cut-off line" data-testid="cutoff" className="border-y-2 border-dashed border-accent bg-accent-soft px-4 py-2 text-sm">
          <span className="font-medium">Cut-off.</span>{" "}
          {above.length === 0
            ? "Nothing fits in this much time."
            : "With this much time, stop here."}
          {below.length > 0 && data.gain_below_cutoff > 0 && (
            <span className="text-fg-muted"> Everything below would add about {gainLabel(data.gain_below_cutoff) ?? "very little"} more.</span>
          )}
        </li>
        {below.map((e) => (
          <TriageRow key={e.item_id} entry={e} below notesHref={topicLinks.get(e.topic_id ?? e.item_id)} />
        ))}
      </ol>
      {data.already_strong.length > 0 && (
        <p className="text-xs text-fg-muted">
          {data.already_strong.length} {data.already_strong.length === 1 ? "topic is" : "topics are"} already strong or
          worth no marks, so they are left out.
        </p>
      )}
    </div>
  );
}

function TriageRow({
  entry: e,
  below = false,
  notesHref,
}: {
  entry: TriageEntry;
  below?: boolean;
  notesHref?: string;
}) {
  return (
    <li value={e.rank} data-rank={e.rank} data-below={below ? "true" : undefined} className={`flex gap-3 px-4 py-3 ${below ? "opacity-70" : ""} not-first:border-t not-first:border-line`}>
      <span className="w-6 shrink-0 pt-0.5 text-right text-sm tabular-nums text-fg-muted">{e.rank}.</span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3">
          {notesHref ? (
            <Link href={notesHref} className="font-medium text-fg underline-offset-2 hover:text-accent hover:underline">
              {e.label}
            </Link>
          ) : (
            <p className="font-medium">{e.label}</p>
          )}
          <div className="flex items-center gap-3">
            <p className="text-sm text-fg-muted tabular-nums">
              {e.partial ? `${formatMinutes(e.minutes_allocated)} of ${formatMinutes(e.minutes_needed)}` : formatMinutes(e.minutes_allocated || e.minutes_needed)}
            </p>
            {notesHref && (
              <Link
                href={notesHref}
                className="shrink-0 rounded border border-line px-2 py-0.5 text-xs font-medium text-accent hover:border-accent hover:bg-accent-soft"
              >
                Notes →
              </Link>
            )}
          </div>
        </div>
        <p className="text-xs text-fg-muted tabular-nums">
          {pointsPerHour(e.marks_per_hour)} per hour · knowledge {percent(e.mastery)} → {percent(e.mastery_after)}
          {e.partial && " · only partly fits"}
        </p>
        {e.reason && <p className="mt-0.5 text-sm text-fg-muted">{e.reason}</p>}
      </div>
    </li>
  );
}

// -- mastery --------------------------------------------------------------------------------------------

function MasteryView({ courseId, version }: { courseId: string; version: number }) {
  const mastery = useResource<Mastery>(`mastery:${courseId}:${version}`, (signal) => api.getMastery(courseId, { signal }));
  if (mastery.error && !mastery.data) {
    return <ErrorMessage onRetry={mastery.reload}>{errorMessage(mastery.error, "Couldn't load mastery.")}</ErrorMessage>;
  }
  if (!mastery.data) return <Spinner label="Loading mastery" />;
  const m = mastery.data;
  if (m.topics.length === 0) return <EmptyState title="No topics yet">Topics appear once your slides are processed.</EmptyState>;
  const rows = masteryByPriority(m);
  return (
    <div className="space-y-4" data-testid="mastery">
      <p className="text-sm" role="status">
        Expected score now: <span className="font-medium tabular-nums">{percent(m.expected_score)}</span> ·{" "}
        {m.mastered_topics} of {m.topics.length} topics mastered. Most marks still at stake first.
      </p>
      <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
        {rows.map((t) => {
          const band = masteryBand(t.p_known);
          return (
            <li key={t.topic_id} className="px-4 py-3" data-band={band}>
              <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                <p className="font-medium">{t.name}</p>
                <p className="text-xs text-fg-muted tabular-nums">
                  {t.exam_weight > 0 ? `${percent(t.exam_weight)} of the exam` : "not in past papers"}
                </p>
              </div>
              <div className="mt-1.5 grid grid-cols-[minmax(0,1fr)_7.5rem] items-center gap-3">
                <div
                  role="img"
                  aria-label={`${t.name}: ${percent(t.p_known)} known`}
                  className="h-2 overflow-hidden rounded-full bg-surface-muted"
                >
                  <div className={`h-full ${band === "weak" ? "bg-warning" : "bg-accent"}`} style={{ width: percent(t.p_known) }} />
                </div>
                <p className="text-sm tabular-nums">
                  {percent(t.p_known)} <span className="text-xs text-fg-muted">{t.mastered ? "✓ Mastered" : MASTERY_LABEL[band]}</span>
                </p>
              </div>
              <p className="mt-1 text-xs text-fg-muted">
                {t.attempts === 0 ? "Not practised yet" : `${t.attempts} ${t.attempts === 1 ? "answer" : "answers"}${t.mean_credit !== null ? `, ${percent(t.mean_credit)} average` : ""}`}
                {t.due_cards > 0 && ` · ${t.due_cards} ${t.due_cards === 1 ? "card" : "cards"} due`}
                {` · about ${formatMinutes(t.hours_to_learn * 60)} to learn`}
              </p>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
