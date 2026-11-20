/**
 * Lazy Supabase browser client.
 *
 * supabase-js is only downloaded when Supabase Auth is configured, so dev mode
 * ships none of it. The session lives in localStorage (the API is a separate
 * FastAPI service that receives the access token as a Bearer header; no Next.js
 * server code needs the session, so cookie-based @supabase/ssr isn't used).
 *
 * The PKCE flow is used for magic links and OAuth: the browser keeps the code
 * verifier, and `detectSessionInUrl` exchanges `?code=` on /auth/callback.
 */
import type { SupabaseClient } from "@supabase/supabase-js";
import { supabaseConfig } from "./auth-config";

let clientPromise: Promise<SupabaseClient> | null = null;

export function getSupabase(): Promise<SupabaseClient> | null {
  if (!supabaseConfig || typeof window === "undefined") return null;
  if (!clientPromise) {
    const { url, key } = supabaseConfig;
    clientPromise = import("@supabase/supabase-js").then(({ createClient }) =>
      createClient(url, key, {
        auth: {
          flowType: "pkce",
          persistSession: true,
          autoRefreshToken: true,
          detectSessionInUrl: true,
          storageKey: "marginalia-auth",
        },
      }),
    );
    clientPromise.catch(() => {
      clientPromise = null;
    });
  }
  return clientPromise;
}
