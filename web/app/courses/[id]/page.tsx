import { Suspense } from "react";
import { CourseView } from "@/components/courses/CourseView";
import { Spinner } from "@/components/ui";

export default function CoursePage({ params }: PageProps<"/courses/[id]">) {
  return (
    <Suspense
      fallback={
        <div className="mx-auto w-full max-w-3xl px-4 py-10">
          <Spinner />
        </div>
      }
    >
      {params.then(({ id }) => (
        <CourseView key={id} id={id} />
      ))}
    </Suspense>
  );
}
