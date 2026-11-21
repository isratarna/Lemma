import type { Metadata } from "next";
import { CoverageSection } from "@/components/course/CoverageSection";

export const metadata: Metadata = { title: "Coverage" };

export default function CourseCoveragePage() {
  return <CoverageSection />;
}
