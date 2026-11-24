import type { Metadata } from "next";
import { ReviewsSection } from "@/components/course/ReviewsSection";

export const metadata: Metadata = { title: "Reviews" };

export default function CourseReviewsPage() {
  return <ReviewsSection />;
}
