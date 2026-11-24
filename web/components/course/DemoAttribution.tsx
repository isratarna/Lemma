import type { Course } from "@/lib/api";

const LICENSE_URL = "https://creativecommons.org/licenses/by-nc-sa/4.0/";
const OCW_URL = "https://ocw.mit.edu/";

/**
 * Credit for the public demo course (MIT OpenCourseWare, CC BY-NC-SA 4.0).
 *
 * When the course carries a description it is shown with the licence; the
 * description is where a course says which material it is. Without one, a
 * fixed notice names MIT OpenCourseWare. The licence line is always there.
 */
export function DemoAttribution({
  course,
  compact = false,
}: {
  course: Pick<Course, "description"> | undefined | null;
  compact?: boolean;
}) {
  const description = course?.description?.trim();
  const links = (
    <>
      <a href={OCW_URL} target="_blank" rel="noreferrer noopener" className="underline underline-offset-2 hover:text-fg">
        MIT OpenCourseWare
      </a>
      ,{" "}
      <a href={LICENSE_URL} target="_blank" rel="noreferrer noopener" className="underline underline-offset-2 hover:text-fg">
        CC BY-NC-SA 4.0
      </a>
    </>
  );
  return (
    <div
      role="note"
      aria-label="Demo course attribution"
      data-testid="demo-attribution"
      className={`text-fg-muted ${compact ? "px-1 text-xs" : "rounded-md border border-line bg-surface px-4 py-2.5 text-xs"}`}
    >
      {description ? (
        <>
          <p className="whitespace-pre-line">{description}</p>
          <p className="mt-1">Licensed under {links}. Non-commercial use, with credit, shared under the same terms.</p>
        </>
      ) : (
        <p>
          Course material from {links}. Non-commercial use, with credit, shared under the same terms. Lemma is not
          affiliated with MIT.
        </p>
      )}
    </div>
  );
}
