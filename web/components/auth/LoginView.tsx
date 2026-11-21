"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useId, useState, type FormEvent } from "react";
import { authMode, oauthProviders, safeNextPath } from "@/lib/auth-config";
import { useAuth } from "@/lib/auth-state";
import { callbackUrl, isPlausibleEmail, providerLabel, signInErrorMessage } from "@/lib/login";
import { getSupabase } from "@/lib/supabase";
import { Button, Notice } from "@/components/ui";

type Sent = { email: string } | null;

export function LoginView() {
  const params = useSearchParams();
  const router = useRouter();
  const auth = useAuth();
  const next = safeNextPath(params.get("next"));
  const callbackError = params.get("error");

  // Already signed in (e.g. came back to /login): carry on.
  useEffect(() => {
    if (auth.status === "signed_in") router.replace(next);
  }, [auth.status, next, router]);

  return (
    <div className="mx-auto w-full max-w-sm px-4 py-12 sm:py-16">
      <h1 className="text-2xl font-semibold tracking-tight">Sign in to Lemma</h1>
      {authMode === "dev" ? (
        <div className="mt-6 space-y-4 text-sm">
          <Notice>
            Sign-in isn&apos;t set up on this server, so Lemma runs in dev mode: everything belongs to one local user
            and no login is needed.
          </Notice>
          <p className="text-fg-muted">
            To turn on sign-in, set <code className="font-mono text-xs">NEXT_PUBLIC_SUPABASE_URL</code> and{" "}
            <code className="font-mono text-xs">NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY</code> (or the anon key) and
            rebuild.
          </p>
          <Link href={next} className="inline-block text-accent underline underline-offset-2">
            Continue to Lemma
          </Link>
        </div>
      ) : (
        <>
          <p className="mt-1 text-sm text-fg-muted">We&apos;ll email you a link. No password needed.</p>
          {callbackError && (
            <div role="alert" className="mt-4 rounded-md border border-danger/30 bg-danger-soft px-3 py-2 text-sm text-danger">
              {callbackError}
            </div>
          )}
          <EmailForm next={next} />
          {oauthProviders.length > 0 && <OAuthButtons next={next} />}
          <p className="mt-8 text-xs text-fg-muted">
            Just looking? Demo courses can be read without an account.{" "}
            <Link href="/" className="underline underline-offset-2 hover:text-fg">
              Browse the demo
            </Link>
          </p>
        </>
      )}
    </div>
  );
}

function EmailForm({ next }: { next: string }) {
  const inputId = useId();
  const errorId = useId();
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<Sent>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const value = email.trim();
    if (!isPlausibleEmail(value)) {
      setError("Enter your email address.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const client = await getSupabase();
      if (!client) throw new Error("Sign-in isn't available.");
      const { error: err } = await client.auth.signInWithOtp({
        email: value,
        options: { emailRedirectTo: callbackUrl(window.location.origin, next) },
      });
      if (err) throw err;
      setSent({ email: value });
    } catch (err) {
      setError(signInErrorMessage(err, "Couldn't send the link. Try again."));
    } finally {
      setBusy(false);
    }
  }

  if (sent) {
    return (
      <div className="mt-6 space-y-3 text-sm" role="status">
        <Notice>
          <p className="font-medium">Check your email</p>
          <p className="mt-1 text-fg-muted">
            We sent a sign-in link to <span className="text-fg">{sent.email}</span>. Open it on this device to
            continue.
          </p>
        </Notice>
        <button
          type="button"
          onClick={() => setSent(null)}
          className="text-fg-muted underline underline-offset-2 hover:text-fg"
        >
          Use a different email
        </button>
      </div>
    );
  }

  return (
    <form onSubmit={submit} className="mt-6" noValidate>
      <label htmlFor={inputId} className="block text-sm font-medium">
        Email
      </label>
      <input
        id={inputId}
        type="email"
        autoComplete="email"
        inputMode="email"
        value={email}
        onChange={(e) => setEmail(e.target.value)}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? errorId : undefined}
        className="mt-1.5 w-full rounded-md border border-line bg-surface px-3 py-2 focus:border-accent"
      />
      {error && (
        <p id={errorId} role="alert" className="mt-1.5 text-sm text-danger">
          {error}
        </p>
      )}
      <Button type="submit" variant="primary" disabled={busy} className="mt-3 w-full py-2">
        {busy ? "Sending…" : "Email me a sign-in link"}
      </Button>
    </form>
  );
}

function OAuthButtons({ next }: { next: string }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function go(provider: string) {
    setBusy(provider);
    setError(null);
    try {
      const client = await getSupabase();
      if (!client) throw new Error("Sign-in isn't available.");
      const { error: err } = await client.auth.signInWithOAuth({
        // Supabase types list known providers; the env var decides which are offered.
        provider: provider as Parameters<typeof client.auth.signInWithOAuth>[0]["provider"],
        options: { redirectTo: callbackUrl(window.location.origin, next) },
      });
      if (err) throw err;
      // The browser is on its way to the provider.
    } catch (err) {
      setError(signInErrorMessage(err, "Couldn't start sign-in."));
      setBusy(null);
    }
  }

  return (
    <div className="mt-6">
      <div className="flex items-center gap-3 text-xs text-fg-muted">
        <span className="h-px flex-1 bg-line" />
        or
        <span className="h-px flex-1 bg-line" />
      </div>
      <div className="mt-4 space-y-2">
        {oauthProviders.map((p) => (
          <Button key={p} onClick={() => void go(p)} disabled={busy !== null} className="w-full py-2">
            {busy === p ? "Redirecting…" : `Continue with ${providerLabel(p)}`}
          </Button>
        ))}
      </div>
      {error && (
        <p role="alert" className="mt-2 text-sm text-danger">
          {error}
        </p>
      )}
    </div>
  );
}
