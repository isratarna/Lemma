import type { Metadata } from "next";
import { ErrataSection } from "@/components/course/ErrataSection";

export const metadata: Metadata = { title: "Errata" };

export default function CourseErrataPage() {
  return <ErrataSection />;
}
