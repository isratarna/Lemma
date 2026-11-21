import type { Metadata } from "next";
import { StudyNotesSection } from "@/components/course/StudyNotesSection";

export const metadata: Metadata = { title: "Study notes" };

export default function CourseNotesPage() {
  return <StudyNotesSection />;
}
