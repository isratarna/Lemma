import type { Metadata } from "next";
import { PlanSection } from "@/components/course/PlanSection";

export const metadata: Metadata = { title: "Exam triage" };

export default function CourseTriagePage() {
  return <PlanSection initialTab="triage" />;
}
