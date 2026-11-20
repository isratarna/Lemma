"use client";

import { useSyncExternalStore } from "react";
import { authMode } from "./auth-config";
import { getSupabase } from "./supabase";

export type AuthState =
  | { status: "dev" }
  | { status: "loading" }
  | { status: "anonymous" }
  | { status: "signed_in"; userId: string; email: string | null };

const DEV: AuthState = { status: "dev" };
const LOADING: AuthState = { status: "loading" };
const ANONYMOUS: AuthState = { status: "anonymous" };

let state: AuthState = authMode === "dev" ? DEV : LOADING;
let started = false;
const listeners = new Set<() => void>();

function set(next: AuthState) {
  const same =
    next.status === state.status &&
    (next.status !== "signed_in" ||
      (state.status === "signed_in" && state.userId === next.userId && state.email === next.email));
  if (same) return;
  state = next;
  for (const fn of listeners) fn();
}

function fromSession(session: { user: { id: string; email?: string | null } } | null): AuthState {
  return session ? { status: "signed_in", userId: session.user.id, email: session.user.email ?? null } : ANONYMOUS;
}

function start() {
  if (started || authMode === "dev") return;
  started = true;
  const clientPromise = getSupabase();
  if (!clientPromise) return;
  clientPromise.then(
    (client) => {
      client.auth.onAuthStateChange((_event, session) => set(fromSession(session)));
      client.auth.getSession().then(
        ({ data }) => set(fromSession(data.session)),
        () => set(ANONYMOUS),
      );
    },
    () => set(ANONYMOUS),
  );
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  start();
  return () => listeners.delete(fn);
}

const serverSnapshot = (): AuthState => (authMode === "dev" ? DEV : LOADING);

export function useAuth(): AuthState {
  return useSyncExternalStore(subscribe, () => state, serverSnapshot);
}

export async function signOut(): Promise<void> {
  const client = await getSupabase();
  if (!client) return;
  await client.auth.signOut();
  set(ANONYMOUS);
}
