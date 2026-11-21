import type { Metadata } from "next";
import { Suspense } from "react";
import { AuthCallback } from "@/components/auth/AuthCallback";
import { Spinner } from "@/components/ui";

export const metadata: Metadata = { title: "Signing in" };

export default function AuthCallbackPage() {
  return (
    <Suspense
      fallback={
        <div className="mx-auto w-full max-w-sm px-4 py-16">
          <Spinner label="Signing you in" />
        </div>
      }
    >
      <AuthCallback />
    </Suspense>
  );
}
