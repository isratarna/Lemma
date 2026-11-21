import { Suspense } from "react";
import { CourseWorkspace } from "@/components/course/CourseWorkspace";
import { Spinner } from "@/components/ui";

export default function CourseLayout({ children, params }: LayoutProps<"/courses/[id]">) {
  return (
    <Suspense
      fallback={
        <div className="mx-auto w-full max-w-6xl px-4 py-10">
          <Spinner />
        </div>
      }
    >
      {params.then(({ id }) => (
        <CourseWorkspace key={id} id={id}>
          {children}
        </CourseWorkspace>
      ))}
    </Suspense>
  );
}
