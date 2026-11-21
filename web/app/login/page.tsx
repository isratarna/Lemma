import type { Metadata } from "next";
import { Suspense } from "react";
import { LoginView } from "@/components/auth/LoginView";
import { Spinner } from "@/components/ui";

export const metadata: Metadata = { title: "Sign in" };

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <div className="mx-auto w-full max-w-sm px-4 py-16">
          <Spinner />
        </div>
      }
    >
      <LoginView />
    </Suspense>
  );
}
