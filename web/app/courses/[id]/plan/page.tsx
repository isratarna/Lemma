import type { Metadata } from "next";
import { PlanSection } from "@/components/course/PlanSection";

export const metadata: Metadata = { title: "Plan" };

export default function CoursePlanPage() {
  return <PlanSection />;
}
