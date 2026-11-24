import type { Metadata } from "next";
import { ExplainSection } from "@/components/course/ExplainSection";

export const metadata: Metadata = { title: "Explain slides" };

export default function CourseExplainPage() {
  return <ExplainSection />;
}
