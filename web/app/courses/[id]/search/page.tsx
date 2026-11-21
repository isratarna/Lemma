import type { Metadata } from "next";
import { Suspense } from "react";
import { SearchSection } from "@/components/course/SearchSection";
import { Spinner } from "@/components/ui";

export const metadata: Metadata = { title: "Search" };

export default function CourseSearchPage() {
  return (
    <Suspense fallback={<Spinner />}>
      <SearchSection />
    </Suspense>
  );
}
