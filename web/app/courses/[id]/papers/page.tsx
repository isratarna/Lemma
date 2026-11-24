import type { Metadata } from "next";
import { PapersSection } from "@/components/course/PapersSection";

export const metadata: Metadata = { title: "Past papers" };

export default function CoursePapersPage() {
  return <PapersSection />;
}
