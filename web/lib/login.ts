/** Pure helpers for /login and /auth/callback. */
import { safeNextPath } from "./auth-config";

/** Where Supabase sends the browser back to after a magic link or OAuth sign-in. */
export function callbackUrl(origin: string, next: string): string {
  const url = new URL("/auth/callback", origin);
  const target = safeNextPath(next, "/");
  if (target !== "/") url.searchParams.set("next", target);
  return url.toString();
}

export function isPlausibleEmail(value: string): boolean {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim()) && value.trim().length <= 254;
}

const PROVIDER_LABELS: Record<string, string> = {
  google: "Google",
  github: "GitHub",
  azure: "Microsoft",
  apple: "Apple",
  gitlab: "GitLab",
};

export function providerLabel(provider: string): string {
  return PROVIDER_LABELS[provider] ?? provider.charAt(0).toUpperCase() + provider.slice(1);
}

/**
 * The error Supabase put in the callback URL (query or #hash), e.g. an expired
 * magic link, as a readable sentence; null if there is none.
 */
export function callbackError(search: string, hash: string): string | null {
  for (const raw of [search, hash]) {
    const params = new URLSearchParams(raw.replace(/^[?#]/, ""));
    const description = params.get("error_description");
    const code = params.get("error_code") ?? params.get("error");
    if (description || code) {
      if (code === "otp_expired") return "That sign-in link has expired or was already used. Send a new one.";
      const text = (description ?? code ?? "").replace(/\+/g, " ").trim();
      return text ? `Sign-in failed: ${text.slice(0, 200)}` : "Sign-in failed.";
    }
  }
  return null;
}

/** A sign-in error as a sentence people can act on. */
export function signInErrorMessage(err: unknown, fallback: string): string {
  const message = err instanceof Error ? err.message.trim() : "";
  if (!message) return fallback;
  if (/failed to fetch|networkerror|load failed/i.test(message)) {
    return "Can't reach the sign-in service. Check your connection and try again.";
  }
  if (/rate limit|too many/i.test(message)) return "Too many attempts. Wait a minute, then try again.";
  return message;
}
