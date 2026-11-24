/** Display logic for past papers: titles, topic confidence, verifier badges, question order. */
import type { ExamType, Paper, PaperUpdate, Question, ReferenceAnswer } from "./api-types";

export const EXAM_TYPES: { value: ExamType; label: string }[] = [
  { value: "quiz", label: "Quiz" },
  { value: "midterm", label: "Midterm" },
  { value: "final", label: "Final" },
  { value: "other", label: "Other" },
];

export function examTypeLabel(t: ExamType | null | undefined): string {
  return EXAM_TYPES.find((e) => e.value === t)?.label ?? "";
}

/** "2019 Spring Midterm", falling back to the title, then the filename. */
export function paperTitle(p: Pick<Paper, "title" | "year" | "term" | "exam_type" | "filename">): string {
  const parts = [p.year ? String(p.year) : "", p.term ?? "", examTypeLabel(p.exam_type)].filter(Boolean);
  if (parts.length > 0) return parts.join(" ");
  return p.title?.trim() || p.filename;
}

export type ConfidenceBand = "high" | "medium" | "low";

export function confidenceBand(c: number): ConfidenceBand {
  if (c >= 0.75) return "high";
  if (c >= 0.5) return "medium";
  return "low";
}

export function confidencePercent(c: number): string {
  if (!Number.isFinite(c)) return "0%";
  return `${Math.round(Math.min(1, Math.max(0, c)) * 100)}%`;
}

export type VerifierKind = "verified" | "disagrees" | "unverifiable" | "unchecked";

export interface VerifierBadge {
  kind: VerifierKind;
  label: string;
  /** One line under the badge (the corrected value, or why it could not be checked). */
  detail: string | null;
}

/**
 * What to say about a reference answer's check. `verdict` is null when the
 * verifier did not run (switched off, or no short final answer to check):
 * that is "Not checked", never "Verified".
 */
export function verifierBadge(
  answer: Pick<
    ReferenceAnswer,
    "verdict" | "verifier_enabled" | "verifier_reason" | "computed" | "corrected_answer" | "final_answer"
  >,
): VerifierBadge {
  switch (answer.verdict) {
    case "agrees":
      return {
        kind: "verified",
        label: "Verified",
        detail: answer.computed ? `Re-computed: ${answer.computed}` : null,
      };
    case "disagrees": {
      const value = answer.corrected_answer ?? answer.computed;
      return {
        kind: "disagrees",
        label: "Disagrees",
        detail: value
          ? `Re-computed value: ${value}${answer.final_answer ? ` (the answer says ${answer.final_answer})` : ""}`
          : (answer.verifier_reason ?? null),
      };
    }
    case "unverifiable":
      return {
        kind: "unverifiable",
        label: "Unverifiable",
        detail: answer.verifier_reason ?? "The checker could not turn this into a calculation.",
      };
    default:
      return {
        kind: "unchecked",
        label: "Not checked",
        detail: answer.verifier_enabled
          ? "There was no short final answer to check."
          : "The answer checker was switched off when this was written.",
      };
  }
}

export interface QuestionRow {
  question: Question;
  depth: number;
}

/**
 * Questions of one paper in reading order with nesting depth (stems before
 * their parts). Orphans (parent not in the list) are shown at depth 0.
 */
export function questionRows(questions: readonly Question[]): QuestionRow[] {
  const sorted = [...questions].sort((a, b) => a.order - b.order);
  const ids = new Set(sorted.map((q) => q.id));
  const depthOf = new Map<string, number>();
  const byId = new Map(sorted.map((q) => [q.id, q]));
  const depth = (q: Question, guard = 0): number => {
    const known = depthOf.get(q.id);
    if (known !== undefined) return known;
    const parent = q.parent_id && ids.has(q.parent_id) && guard < 8 ? byId.get(q.parent_id) : undefined;
    const d = parent ? depth(parent, guard + 1) + 1 : 0;
    depthOf.set(q.id, d);
    return d;
  };
  return sorted.map((q) => ({ question: q, depth: depth(q) }));
}

export function questionsByDocument(questions: readonly Question[]): Map<string, Question[]> {
  const map = new Map<string, Question[]>();
  for (const q of questions) {
    const list = map.get(q.document_id);
    if (list) list.push(q);
    else map.set(q.document_id, [q]);
  }
  return map;
}

export interface PaperForm {
  year: string;
  term: string;
  examType: ExamType | "";
}

export function formFromPaper(p: Paper): PaperForm {
  return { year: p.year ? String(p.year) : "", term: p.term ?? "", examType: p.exam_type ?? "" };
}

/** Form -> PATCH body, or the first error. Blank fields clear the value. */
export function paperPatch(form: PaperForm): { ok: true; patch: PaperUpdate } | { ok: false; error: string } {
  const yearText = form.year.trim();
  let year: number | null = null;
  if (yearText) {
    if (!/^\d{4}$/.test(yearText)) return { ok: false, error: "Year must be four digits, like 2019." };
    year = Number(yearText);
    if (year < 1950 || year > 2100) return { ok: false, error: "Year must be between 1950 and 2100." };
  }
  const term = form.term.trim();
  if (term.length > 32) return { ok: false, error: "Term can be at most 32 characters." };
  return { ok: true, patch: { year, term: term || null, exam_type: form.examType || null } };
}

/** How many leaf questions already have a reference answer. */
export function answerCounts(questions: readonly Question[]): { leaves: number; answered: number } {
  const leaves = questions.filter((q) => q.is_leaf);
  return { leaves: leaves.length, answered: leaves.filter((q) => q.answer).length };
}
