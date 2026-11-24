import type { Metadata } from "next";
import { PracticeSection } from "@/components/course/PracticeSection";

export const metadata: Metadata = { title: "Practice" };

export default function CoursePracticePage() {
  return <PracticeSection />;
}
