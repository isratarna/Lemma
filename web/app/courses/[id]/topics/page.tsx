import type { Metadata } from "next";
import { TopicsSection } from "@/components/course/TopicsSection";

export const metadata: Metadata = { title: "Topics" };

export default function CourseTopicsPage() {
  return <TopicsSection />;
}
