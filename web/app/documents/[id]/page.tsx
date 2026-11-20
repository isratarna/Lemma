import { Suspense } from "react";
import { Reader } from "@/components/reader/Reader";
import { Spinner } from "@/components/ui";

export default function DocumentPage({ params }: PageProps<"/documents/[id]">) {
  return (
    <Suspense
      fallback={
        <div className="flex justify-center py-16">
          <Spinner label="Opening" />
        </div>
      }
    >
      {params.then(({ id }) => (
        <Reader key={id} id={id} />
      ))}
    </Suspense>
  );
}
