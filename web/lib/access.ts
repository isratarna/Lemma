/**
 * What the current visitor may do with a course.
 *
 * - Dev mode: everything except demo courses (the backend's dev user owns
 *   every other course).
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

/**
 * A demo course: flagged on the course itself, or listed in GET /me's
 * `demo_course_ids` (the backend's DEMO_COURSE_IDS).
 */
export function isDemoCourse(
  course: (Pick<Course, "is_demo"> & { id?: string }) | undefined | null,
  demoIds: ReadonlySet<string> = new Set(),
): boolean {
  if (!course) return false;
  const loose = course as { is_demo?: unknown; demo?: unknown };
  if (loose.is_demo === true || loose.demo === true) return true;
  return typeof course.id === "string" && demoIds.has(course.id);
}

export function courseAccess(
  course: (Pick<Course, "is_demo" | "can_edit"> & { id?: string }) | undefined | null,
  auth: AuthState,
  demoIds: ReadonlySet<string> = new Set(),
): CourseAccess {
  const flaggedDemo = isDemoCourse(course, demoIds);
  switch (auth.status) {
    case "loading":
      return { demo: false, readOnly: true };
    case "anonymous":
      return { demo: true, readOnly: true };
    case "dev":
    case "signed_in":
      // The backend refuses writes to demo courses for everyone, dev user included.
      if (typeof course?.can_edit === "boolean") return { demo: flaggedDemo, readOnly: !course.can_edit };
      return { demo: flaggedDemo, readOnly: flaggedDemo };
  }
}
