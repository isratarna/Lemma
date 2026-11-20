/**
 * Auth configuration, read from public env vars at build time.
 *
 * - `NEXT_PUBLIC_SUPABASE_URL` plus a client key turn on Supabase Auth.
 * - The key may be the newer "publishable" key (`sb_publishable_...`, env var
 *   `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`) or the legacy anon JWT
 *   (`NEXT_PUBLIC_SUPABASE_ANON_KEY`). The publishable key wins if both are set.
 * - With neither set the app runs in dev mode: no login, no auth header, and the
 *   backend's single dev user (AUTH_MODE=dev) owns everything.
 *
 * Next.js inlines `process.env.NEXT_PUBLIC_*` only when accessed literally, so
 * every variable is spelled out below.
 */

export type AuthMode = "dev" | "supabase";

export interface SupabaseConfig {
  url: string;
  key: string;
}

export interface AuthEnv {
  NEXT_PUBLIC_SUPABASE_URL?: string;
  NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY?: string;
  NEXT_PUBLIC_SUPABASE_ANON_KEY?: string;
}

const clean = (v: string | undefined) => (v ?? "").trim();

export function readSupabaseConfig(env: AuthEnv): SupabaseConfig | null {
  const url = clean(env.NEXT_PUBLIC_SUPABASE_URL).replace(/\/+$/, "");
  const key =
    clean(env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY) || clean(env.NEXT_PUBLIC_SUPABASE_ANON_KEY);
  if (!url || !key) return null;
  return { url, key };
}

/** OAuth providers to offer on /login, e.g. "google". Each must be enabled in Supabase. */
export function parseOAuthProviders(raw: string | undefined): string[] {
  return Array.from(
    new Set(
      clean(raw)
        .split(",")
        .map((p) => p.trim().toLowerCase())
        .filter((p) => /^[a-z0-9_-]+$/.test(p)),
    ),
  );
}

export const supabaseConfig: SupabaseConfig | null = readSupabaseConfig({
  NEXT_PUBLIC_SUPABASE_URL: process.env.NEXT_PUBLIC_SUPABASE_URL,
  NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY,
  NEXT_PUBLIC_SUPABASE_ANON_KEY: process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY,
});

export const authMode: AuthMode = supabaseConfig ? "supabase" : "dev";

export const oauthProviders: string[] = parseOAuthProviders(
  process.env.NEXT_PUBLIC_SUPABASE_OAUTH_PROVIDERS,
);

/**
 * Where to send someone after login. Only same-origin paths are allowed, so a
 * crafted `?next=https://evil.example` can't turn login into an open redirect.
 */
export function safeNextPath(raw: string | null | undefined, fallback = "/"): string {
  if (!raw) return fallback;
  let value = raw.trim();
  try {
    // Accept an encoded value once; never decode twice.
    if (/%2f/i.test(value) && !value.includes("/")) value = decodeURIComponent(value);
  } catch {
    return fallback;
  }
  if (!value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) return fallback;
  if (/[\u0000-\u001f]/.test(value)) return fallback;
  // Never bounce back into the login flow itself.
  if (value === "/login" || value.startsWith("/login?") || value.startsWith("/auth/")) {
    return fallback;
  }
  return value;
}

export function loginHref(next: string | null | undefined): string {
  const target = safeNextPath(next, "");
  return target && target !== "/" ? `/login?next=${encodeURIComponent(target)}` : "/login";
}
