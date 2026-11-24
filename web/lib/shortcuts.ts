/** Keyboard handling for the review screen (kept pure so it can be tested). */
import type { GradeName } from "./api-types";

export const GRADE_KEYS: Record<string, GradeName> = {
  "1": "again",
  "2": "hard",
  "3": "good",
  "4": "easy",
};

export type ReviewAction = { type: "reveal" } | { type: "grade"; grade: GradeName } | null;

export interface KeyLike {
  key: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  repeat?: boolean;
  /** Where the key was pressed. */
  target?: object | null;
}

/** True when the key was typed into a field (or has a modifier): shortcuts must not fire. */
export function isTypingContext(e: KeyLike): boolean {
  if (e.ctrlKey || e.metaKey || e.altKey) return true;
  const t = e.target as { tagName?: string; isContentEditable?: boolean } | null | undefined;
  if (!t) return false;
  if (t.isContentEditable) return true;
  const tag = (t.tagName ?? "").toUpperCase();
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
}

/**
 * Space or Enter shows the answer; 1-4 grade it (Again, Hard, Good, Easy) once
 * the answer is showing. Held keys, modified keys and typing are ignored, and
 * a focused button (or Enter on a focused link) keeps its own behaviour.
 */
export function reviewKeyAction(state: { revealed: boolean; busy?: boolean }, e: KeyLike): ReviewAction {
  if (e.repeat || state.busy || isTypingContext(e)) return null;
  const tag = ((e.target as { tagName?: string } | null | undefined)?.tagName ?? "").toUpperCase();
  if (e.key === " " || e.key === "Enter" || e.key === "Spacebar") {
    if (state.revealed) return null;
    // A focused button keeps both keys. A focused link only activates on Enter, so Space still
    // works right after you click a link to get here.
    if (tag === "BUTTON" || (tag === "A" && e.key === "Enter")) return null;
    return { type: "reveal" };
  }
  const grade = GRADE_KEYS[e.key];
  if (grade && state.revealed) return { type: "grade", grade };
  return null;
}
