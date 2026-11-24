import type { Metadata } from "next";
import { TrendsSection } from "@/components/course/TrendsSection";

export const metadata: Metadata = { title: "Trends" };

export default function CourseTrendsPage() {
  return <TrendsSection />;
}
