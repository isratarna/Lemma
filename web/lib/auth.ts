/**
 * Auth seam: the headers every API call sends, and what happens on a 401.
 *
 * - Dev mode (no Supabase env vars): no header; the backend's AUTH_MODE=dev
 *   user owns everything, exactly like before login existed.
 * - Supabase mode: `Authorization: Bearer <access token>`. The token is
 *   refreshed when it is about to expire, and once more when the API answers
 *   401. If that doesn't help, the browser goes to /login and comes back to the
 *   same page afterwards.
 * - Anonymous visitors send no header, so the backend can serve demo courses
 *   read-only.
 *
 * Every API call (including the PDF fetch done by pdf.js) goes through
 * `getAuthHeaders`, so no other module needs to know how auth works.
 */
import { authMode, loginHref, type AuthMode } from "./auth-config";
import { getSupabase } from "./supabase";

export type AuthHeaders = Record<string, string>;

export interface SessionLike {
  access_token: string;
  /** Unix seconds. */
  expires_at?: number | null;
}

export interface SessionSource {
  getSession(): Promise<SessionLike | null>;
  refreshSession(): Promise<SessionLike | null>;
}

/** Refresh a token this close to expiry instead of sending it. */
export const REFRESH_MARGIN_SECONDS = 60;

export function createAuthHeaderProvider(
  source: SessionSource | null,
  now: () => number = () => Date.now(),
) {
  let inflight: Promise<SessionLike | null> | null = null;

  // Concurrent callers share one refresh (refresh tokens are single-use).
  const refresh = (): Promise<SessionLike | null> => {
    if (!source) return Promise.resolve(null);
    if (!inflight) {
      inflight = source
        .refreshSession()
        .catch(() => null)
        .finally(() => {
          inflight = null;
        });
    }
    return inflight;
  };

  async function getHeaders(): Promise<AuthHeaders> {
    if (!source) return {};
    let session = await source.getSession().catch(() => null);
    if (session?.expires_at) {
      const msLeft = session.expires_at * 1000 - now();
      if (msLeft < REFRESH_MARGIN_SECONDS * 1000) {
        const fresh = await refresh();
        // If the refresh failed, a token that hasn't quite expired is still worth sending.
        session = fresh ?? (msLeft > 0 ? session : null);
      }
    }
    return session?.access_token ? { Authorization: `Bearer ${session.access_token}` } : {};
  }

  /** Force a refresh; true if a new access token is now available. */
  async function forceRefresh(): Promise<boolean> {
    const fresh = await refresh();
    return Boolean(fresh?.access_token);
  }

  return { getHeaders, forceRefresh };
}

export type UnauthorizedOutcome = "retry" | "redirected" | "ignored";

export interface UnauthorizedContext {
  /** 0 on the first 401 for a request, 1 after a retry. */
  attempt: number;
  /** False for calls that handle anonymous access themselves. */
  redirect: boolean;
}

export function createUnauthorizedHandler(deps: {
  mode: AuthMode;
  refresh: () => Promise<boolean>;
  navigate: (href: string) => void;
  currentPath: () => string;
}) {
  return async ({ attempt, redirect }: UnauthorizedContext): Promise<UnauthorizedOutcome> => {
    if (deps.mode === "dev") return "ignored";
    if (attempt === 0 && (await deps.refresh())) return "retry";
    if (!redirect) return "ignored";
    const path = deps.currentPath();
    if (path === "/login" || path.startsWith("/login?") || path.startsWith("/auth/")) {
      return "ignored";
    }
    deps.navigate(loginHref(path));
    return "redirected";
  };
}

const supabaseSessionSource: SessionSource = {
  async getSession() {
    const client = await getSupabase();
    if (!client) return null;
    const { data } = await client.auth.getSession();
    return data.session;
  },
  async refreshSession() {
    const client = await getSupabase();
    if (!client) return null;
    const { data, error } = await client.auth.refreshSession();
    return error ? null : data.session;
  },
};

const provider = createAuthHeaderProvider(authMode === "supabase" ? supabaseSessionSource : null);

export const getAuthHeaders: () => Promise<AuthHeaders> = provider.getHeaders;

export const handleUnauthorized = createUnauthorizedHandler({
  mode: authMode,
  refresh: provider.forceRefresh,
  navigate: (href) => window.location.assign(href),
  currentPath: () => `${window.location.pathname}${window.location.search}`,
});
