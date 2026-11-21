"use client";

import { useEffect, useState } from "react";
import { api, isApiError, type Me } from "./api";
import { useAuth, type AuthState } from "./auth-state";

/**
 * GET /me, shared by every component that asks (one request per identity).
 *
 * `undefined` while loading; `null` when the backend has no /me (older API) or
 * the visitor is anonymous and no demo is configured (401). Other errors also
 * give `null`: demo detection is a nicety, never a reason to block the page.
 */
const cache = new Map<string, Promise<Me | null>>();

export function identityKey(auth: AuthState): string | null {
  switch (auth.status) {
    case "loading":
      return null;
    case "signed_in":
      return `user:${auth.userId}`;
    default:
      return auth.status;
  }
}

function load(key: string): Promise<Me | null> {
  let p = cache.get(key);
  if (!p) {
    p = api.getMe().catch((e: unknown) => {
      // Transient failures shouldn't stick: forget them so the next mount retries.
      if (!isApiError(e) || e.retryable) cache.delete(key);
      return null;
    });
    cache.set(key, p);
  }
  return p;
}

export function useMe(): Me | null | undefined {
  const auth = useAuth();
  const key = identityKey(auth);
  const [state, setState] = useState<{ key: string | null; me: Me | null | undefined }>({
    key: null,
    me: undefined,
  });

  useEffect(() => {
    if (key === null) return;
    let live = true;
    load(key).then((me) => {
      if (live) setState({ key, me });
    });
    return () => {
      live = false;
    };
  }, [key]);

  return state.key === key ? state.me : undefined;
}

/** Demo course ids as a set (empty while loading or when the API has none). */
export function demoCourseIds(me: Me | null | undefined): ReadonlySet<string> {
  return new Set(me?.demo_course_ids ?? []);
}
