import type { Metadata } from "next";
import { Suspense } from "react";
import { ExplanationViewer } from "@/components/explain/ExplanationViewer";
import { Spinner } from "@/components/ui";

export const metadata: Metadata = { title: "Explanation" };

export default function ExplanationPage({ params }: PageProps<"/explanations/[id]">) {
  return (
    <Suspense
      fallback={
        <div className="flex justify-center py-16">
          <Spinner label="Opening" />
        </div>
      }
    >
      {params.then(({ id }) => (
        <ExplanationViewer key={id} id={id} />
      ))}
    </Suspense>
  );
}
