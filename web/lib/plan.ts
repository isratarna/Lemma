/** Formatting and small decisions for the study plan, triage, mastery and review cards. */
import type { Topic } from "./api";
import type { Deck, SlideIndex } from "./citations";
import type {
  ExamSettingsInput,
  Mastery,
  Plan,
  PlanBlockKind,
  PlanTopicInput,
  Triage,
  TriageEntry,
} from "./api-types";

export function formatMinutes(minutes: number): string {
  const m = Math.max(0, Math.round(minutes));
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  const rest = m % 60;
  return rest ? `${h} h ${rest} min` : `${h} h`;
}

/** A card interval in seconds as a short button label: "10 min", "3 d", "2 mo". */
export function intervalLabel(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "now";
  if (seconds < 60) return "<1 min";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.round(seconds / 3600);
  if (hours < 24) return `${hours} h`;
  const days = Math.round(seconds / 86400);
  if (days < 30) return `${days} d`;
  const months = Math.round(days / 30);
  if (months < 12) return `${months} mo`;
  const years = Math.round((days / 365) * 10) / 10;
  return `${years} y`;
}

export const percent = (v: number) => `${Math.round(Math.min(1, Math.max(0, v)) * 100)}%`;

/** YYYY-MM-DD as a UTC midnight timestamp (no timezone drift). */
export function isoDay(iso: string): number {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return NaN;
  return Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
}

export function daysBetween(fromIso: string, toIso: string): number {
  return Math.round((isoDay(toIso) - isoDay(fromIso)) / 86_400_000);
}

/** "Today", "Tomorrow", then "Wed 26 Nov". */
export function dayLabel(iso: string, todayIso: string): string {
  const diff = daysBetween(todayIso, iso);
  if (diff === 0) return "Today";
  if (diff === 1) return "Tomorrow";
  const t = isoDay(iso);
  if (Number.isNaN(t)) return iso;
  return new Date(t).toLocaleDateString("en-GB", {
    weekday: "short",
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  });
}

export const BLOCK_KIND_LABEL: Record<PlanBlockKind, string> = {
  learn: "Learn",
  revisit: "Recap",
  review: "Review mistakes",
  light_review: "Light review",
};

export interface ScoreChange {
  before: string;
  after: string;
  /** "+19 points", "no change" or "−2 points". */
  gain: string;
}

export function scoreChange(before: number, after: number): ScoreChange {
  const pts = Math.round(after * 100) - Math.round(before * 100);
  return {
    before: percent(before),
    after: percent(after),
    gain: pts === 0 ? "no change" : `${pts > 0 ? "+" : "−"}${Math.abs(pts)} ${Math.abs(pts) === 1 ? "point" : "points"}`,
  };
}

/** "Strength 35% → 62%" for one block, or null for review blocks. */
export function blockMastery(before: number | null, after: number | null): string | null {
  if (before === null || after === null) return null;
  return `${percent(before)} → ${percent(after)}`;
}

/** Names of the topics the plan could not fit in, in the course's order. */
export function uncoveredNames(plan: Pick<Plan, "topics_not_covered">, inputs: readonly PlanTopicInput[]): string[] {
  const names = new Map(inputs.map((i) => [i.topic_id, i.name]));
  return plan.topics_not_covered.map((id) => names.get(id) ?? "Unnamed topic");
}

export interface TriageSplit {
  above: TriageEntry[];
  below: TriageEntry[];
}

/**
 * Entries split at the cut-off line: everything ranked up to `cutoff_rank`
 * (or flagged `above_cutoff`) is worth the time, the rest is not.
 */
export function splitTriage(t: Pick<Triage, "entries" | "cutoff_rank">): TriageSplit {
  const sorted = [...t.entries].sort((a, b) => a.rank - b.rank);
  const above: TriageEntry[] = [];
  const below: TriageEntry[] = [];
  for (const e of sorted) {
    (e.rank <= t.cutoff_rank && e.above_cutoff !== false ? above : below).push(e);
  }
  return { above, below };
}

/** "3 days, 10 hours" from the request, or the budget in minutes when the API worked it out. */
export function triageBudgetLabel(t: Pick<Triage, "days" | "hours" | "budget_minutes">): string {
  const hours = t.hours > 0 ? t.hours : t.budget_minutes / 60;
  const h = `${Math.round(hours * 10) / 10} ${Math.round(hours * 10) / 10 === 1 ? "hour" : "hours"}`;
  return t.days !== null ? `${t.days} ${t.days === 1 ? "day" : "days"}, ${h}` : h;
}

export type MasteryBand = "strong" | "building" | "weak";

export function masteryBand(p: number): MasteryBand {
  if (p >= 0.8) return "strong";
  if (p >= 0.5) return "building";
  return "weak";
}

export const MASTERY_LABEL: Record<MasteryBand, string> = {
  strong: "Strong",
  building: "Building",
  weak: "Weak",
};

/** Topics by how many marks are still at stake: exam weight x what you don't know yet. */
export function masteryByPriority(m: Pick<Mastery, "topics">) {
  return [...m.topics].sort(
    (a, b) =>
      b.exam_weight * (1 - b.p_known) - a.exam_weight * (1 - a.p_known) ||
      a.order - b.order ||
      a.name.localeCompare(b.name),
  );
}

// -- exam settings form -----------------------------------------------------------------

export interface ExamForm {
  date: string;
  hours: string;
  timezone: string;
}

export function isValidTimezone(name: string): boolean {
  if (!name.trim()) return false;
  try {
    new Intl.DateTimeFormat("en", { timeZone: name.trim() });
    return true;
  } catch {
    return false;
  }
}

export type ExamValidation =
  | { ok: true; input: ExamSettingsInput }
  | { ok: false; errors: Partial<Record<keyof ExamForm, string>> };

/** Validate the exam form. An empty date is allowed (no exam date yet) and is saved as null. */
export function validateExamForm(form: ExamForm, todayIso: string): ExamValidation {
  const errors: Partial<Record<keyof ExamForm, string>> = {};
  const date = form.date.trim();
  if (date) {
    if (Number.isNaN(isoDay(date)) || !/^\d{4}-\d{2}-\d{2}$/.test(date)) errors.date = "Enter the date as YYYY-MM-DD.";
    else if (daysBetween(todayIso, date) < 0) errors.date = "That date has passed.";
  }
  const hoursText = form.hours.trim().replace(",", ".");
  const hours = hoursText === "" ? NaN : Number(hoursText);
  if (!Number.isFinite(hours) || hours < 0 || hours > 24) errors.hours = "Enter hours between 0 and 24.";
  if (!isValidTimezone(form.timezone)) errors.timezone = "Use a timezone name such as Asia/Dhaka or Europe/London.";
  if (Object.keys(errors).length > 0) return { ok: false, errors };
  return {
    ok: true,
    input: {
      exam_date: date || null,
      hours_per_day: Math.round(hours * 100) / 100,
      timezone: form.timezone.trim(),
    },
  };
}

/**
 * A block's expected gain as a share of the whole exam, in points ("+3.2 points"),
 * or null when it adds nothing worth saying. (The API's `expected_gain` is exam
 * weight x change in mastery, so 0.032 is 3.2 points of the exam.)
 */
export function gainLabel(gain: number): string | null {
  if (!Number.isFinite(gain) || gain * 100 < 0.05) return null;
  const pts = gain * 100;
  const v = pts >= 10 ? Math.round(pts) : Math.round(pts * 10) / 10;
  return `+${v} ${v === 1 ? "point" : "points"}`;
}

/**
 * Marks gained per hour of study. The API's `marks_per_hour` is a share of the whole
 * exam per hour (1.05 = 105 points of a 100-point exam per hour), so show it as points.
 */
export function pointsPerHour(v: number): string {
  if (!Number.isFinite(v) || v <= 0) return "0 points";
  const pts = v * 100;
  const n = pts >= 10 ? Math.round(pts) : Math.round(pts * 10) / 10;
  return `${n} ${n === 1 ? "point" : "points"}`;
}

/** Map each topic id to the study-notes chapter + anchor URL where its bullets live. */
export function buildTopicNotesLinks(
  courseId: string,
  decks: readonly Deck[],
  topics: readonly Pick<Topic, "id" | "slide_ids">[],
  slideIndex: SlideIndex,
): Map<string, string> {
  const base = `/courses/${encodeURIComponent(courseId)}/notes`;
  const deckOrder = new Map(decks.map((d, i) => [d.document.id, i]));
  const out = new Map<string, string>();
  for (const t of topics) {
    let bestDoc: string | null = null;
    let bestRank = Infinity;
    for (const sid of t.slide_ids) {
      const ref = slideIndex.byId.get(sid);
      if (!ref) continue;
      const rank = deckOrder.get(ref.documentId) ?? Infinity;
      if (rank < bestRank) {
        bestRank = rank;
        bestDoc = ref.documentId;
      }
    }
    out.set(
      t.id,
      bestDoc ? `${base}?chapter=${encodeURIComponent(bestDoc)}#topic-${encodeURIComponent(t.id)}` : base,
    );
  }
  return out;
}
