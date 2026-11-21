"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { authMode, loginHref, safeNextPath } from "@/lib/auth-config";
import { callbackError } from "@/lib/login";
import { getSupabase } from "@/lib/supabase";
import { Spinner } from "@/components/ui";

/**
 * Landing page for magic links and OAuth. supabase-js (PKCE, detectSessionInUrl)
 * exchanges the `?code=` while it initialises; once a session exists we go on
 * to `next`. Errors in the URL go back to /login with a readable message.
 */
export function AuthCallback() {
  const params = useSearchParams();
  const router = useRouter();
  const next = safeNextPath(params.get("next"));
  const [failed, setFailed] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    const urlError = callbackError(window.location.search, window.location.hash);
    if (urlError) {
      const back = new URL(loginHref(next), window.location.origin);
      back.searchParams.set("error", urlError);
      router.replace(`${back.pathname}${back.search}`);
      return;
    }
    const clientPromise = getSupabase();
    if (authMode === "dev" || !clientPromise) {
      router.replace(next);
      return;
    }
    clientPromise
      .then(async (client) => {
        const { data, error } = await client.auth.getSession();
        if (!live) return;
        if (data.session) router.replace(next);
        else setFailed(error?.message || "That sign-in link has expired or was already used.");
      })
      .catch(() => {
        if (live) setFailed("Couldn't finish signing in. Check your connection and try again.");
      });
    return () => {
      live = false;
    };
  }, [next, router]);

  return (
    <div className="mx-auto w-full max-w-sm px-4 py-16">
      {failed ? (
        <div className="space-y-4">
          <h1 className="text-xl font-semibold tracking-tight">Sign-in didn&apos;t finish</h1>
          <p role="alert" className="text-sm text-danger">
            {failed}
          </p>
          <Link href={loginHref(next)} className="inline-block text-sm text-accent underline underline-offset-2">
            Back to sign in
          </Link>
        </div>
      ) : (
        <Spinner label="Signing you in" />
      )}
    </div>
  );
}
