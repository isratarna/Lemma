/**
 * What the current visitor may do with a course.
 *
 * - Dev mode: everything (the backend's dev user owns every course).
 * - Anonymous visitors (Supabase mode, not signed in) can only open demo
 *   courses, read-only; anything they can see is treated as a demo.
 * - A signed-in user can edit their own courses. Demo courses are read-only
 *   unless the backend says `can_edit: true`.
 * - While the session is still loading, stay read-only so nothing is written
 *   before we know who is asking.
 */
import type { Course } from "./api";
import type { AuthState } from "./auth-state";

export interface CourseAccess {
  /** Show the "Demo course" banner. */
  demo: boolean;
  /** Disable uploads, generation and margin pads. */
  readOnly: boolean;
}

export function isDemoCourse(course: Pick<Course, "is_demo"> | undefined | null): boolean {
  if (!course) return false;
  const loose = course as { is_demo?: unknown; demo?: unknown };
  return loose.is_demo === true || loose.demo === true;
}

export function courseAccess(
  course: Pick<Course, "is_demo" | "can_edit"> | undefined | null,
  auth: AuthState,
): CourseAccess {
  const flaggedDemo = isDemoCourse(course);
  switch (auth.status) {
    case "dev":
      return { demo: flaggedDemo, readOnly: course?.can_edit === false };
    case "loading":
      return { demo: false, readOnly: true };
    case "anonymous":
      return { demo: true, readOnly: true };
    case "signed_in":
      if (typeof course?.can_edit === "boolean") return { demo: flaggedDemo, readOnly: !course.can_edit };
      return { demo: flaggedDemo, readOnly: flaggedDemo };
  }
}
