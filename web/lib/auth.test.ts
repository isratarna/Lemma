import { describe, expect, it, vi } from "vitest";
import { loginHref, parseOAuthProviders, readSupabaseConfig, safeNextPath } from "./auth-config";
import { courseAccess } from "./access";
import { createAuthHeaderProvider, createUnauthorizedHandler, type SessionLike, type SessionSource } from "./auth";

const NOW = 1_800_000_000_000; // ms
const inSeconds = (s: number) => Math.floor(NOW / 1000) + s;

function source(session: { access_token: string; expires_at?: number } | null, refreshed: typeof session = null) {
  const s: SessionSource = {
    getSession: vi.fn(async () => session),
    refreshSession: vi.fn(async () => refreshed),
  };
  return s;
}

describe("auth config", () => {
  it("is dev mode unless both URL and a key are set", () => {
    expect(readSupabaseConfig({})).toBeNull();
    expect(readSupabaseConfig({ NEXT_PUBLIC_SUPABASE_URL: "https://x.supabase.co" })).toBeNull();
    expect(readSupabaseConfig({ NEXT_PUBLIC_SUPABASE_ANON_KEY: "anon" })).toBeNull();
    expect(
      readSupabaseConfig({ NEXT_PUBLIC_SUPABASE_URL: " https://x.supabase.co/ ", NEXT_PUBLIC_SUPABASE_ANON_KEY: "anon" }),
    ).toEqual({ url: "https://x.supabase.co", key: "anon" });
  });

  it("prefers the publishable key over the legacy anon key", () => {
    expect(
      readSupabaseConfig({
        NEXT_PUBLIC_SUPABASE_URL: "https://x.supabase.co",
        NEXT_PUBLIC_SUPABASE_ANON_KEY: "anon",
        NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_123",
      })?.key,
    ).toBe("sb_publishable_123");
  });

  it("parses OAuth providers", () => {
    expect(parseOAuthProviders(undefined)).toEqual([]);
    expect(parseOAuthProviders(" Google, github,google,<bad>")).toEqual(["google", "github"]);
  });
});

describe("safeNextPath / loginHref", () => {
  it("only allows same-origin paths", () => {
    expect(safeNextPath("/courses/1?tab=x")).toBe("/courses/1?tab=x");
    expect(safeNextPath("%2Fcourses%2F1")).toBe("/courses/1");
    for (const bad of ["https://evil.example", "//evil.example", "/\\evil", "javascript:alert(1)", "", null]) {
      expect(safeNextPath(bad)).toBe("/");
    }
    expect(safeNextPath("/login?next=/x")).toBe("/");
    expect(safeNextPath("/auth/callback")).toBe("/");
  });

  it("builds the login URL with a return path", () => {
    expect(loginHref("/documents/d1?slide=3")).toBe("/login?next=%2Fdocuments%2Fd1%3Fslide%3D3");
    expect(loginHref("/")).toBe("/login");
    expect(loginHref("https://evil.example")).toBe("/login");
  });
});

describe("createAuthHeaderProvider", () => {
  it("sends nothing in dev mode", async () => {
    await expect(createAuthHeaderProvider(null).getHeaders()).resolves.toEqual({});
  });

  it("sends nothing for anonymous visitors", async () => {
    const s = source(null);
    await expect(createAuthHeaderProvider(s, () => NOW).getHeaders()).resolves.toEqual({});
    expect(s.refreshSession).not.toHaveBeenCalled();
  });

  it("sends the access token as a Bearer header", async () => {
    const s = source({ access_token: "tok", expires_at: inSeconds(3600) });
    await expect(createAuthHeaderProvider(s, () => NOW).getHeaders()).resolves.toEqual({
      Authorization: "Bearer tok",
    });
    expect(s.refreshSession).not.toHaveBeenCalled();
  });

  it("refreshes a token that is about to expire", async () => {
    const s = source({ access_token: "old", expires_at: inSeconds(20) }, { access_token: "new", expires_at: inSeconds(3600) });
    await expect(createAuthHeaderProvider(s, () => NOW).getHeaders()).resolves.toEqual({
      Authorization: "Bearer new",
    });
  });

  it("falls back to a still-valid token if refreshing fails, but never sends an expired one", async () => {
    const soon = source({ access_token: "old", expires_at: inSeconds(20) }, null);
    await expect(createAuthHeaderProvider(soon, () => NOW).getHeaders()).resolves.toEqual({
      Authorization: "Bearer old",
    });
    const expired = source({ access_token: "old", expires_at: inSeconds(-5) }, null);
    await expect(createAuthHeaderProvider(expired, () => NOW).getHeaders()).resolves.toEqual({});
  });

  it("shares one refresh between concurrent callers", async () => {
    let resolve!: (v: SessionLike | null) => void;
    const refreshSession = vi.fn(() => new Promise<SessionLike | null>((r) => (resolve = r)));
    const s: SessionSource = {
      getSession: async () => ({ access_token: "old", expires_at: inSeconds(1) }),
      refreshSession,
    };
    const p = createAuthHeaderProvider(s, () => NOW);
    const a = p.getHeaders();
    const b = p.forceRefresh();
    await Promise.resolve();
    await Promise.resolve();
    resolve({ access_token: "new" });
    await expect(a).resolves.toEqual({ Authorization: "Bearer new" });
    await expect(b).resolves.toBe(true);
    expect(refreshSession).toHaveBeenCalledTimes(1);
  });
});

describe("createUnauthorizedHandler", () => {
  function handler(mode: "dev" | "supabase", refreshOk: boolean, path = "/courses/c1") {
    const navigate = vi.fn();
    const refresh = vi.fn(async () => refreshOk);
    const h = createUnauthorizedHandler({ mode, refresh, navigate, currentPath: () => path });
    return { h, navigate, refresh };
  }

  it("does nothing in dev mode", async () => {
    const { h, navigate, refresh } = handler("dev", true);
    await expect(h({ attempt: 0, redirect: true })).resolves.toBe("ignored");
    expect(refresh).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
  });

  it("retries once after a successful refresh", async () => {
    const { h, navigate } = handler("supabase", true);
    await expect(h({ attempt: 0, redirect: true })).resolves.toBe("retry");
    expect(navigate).not.toHaveBeenCalled();
  });

  it("redirects to /login with the current page as next", async () => {
    const { h, navigate } = handler("supabase", false, "/documents/d1?slide=2");
    await expect(h({ attempt: 0, redirect: true })).resolves.toBe("redirected");
    expect(navigate).toHaveBeenCalledWith("/login?next=%2Fdocuments%2Fd1%3Fslide%3D2");
  });

  it("redirects when the retried request is still unauthorised", async () => {
    const { h, navigate, refresh } = handler("supabase", true);
    await expect(h({ attempt: 1, redirect: true })).resolves.toBe("redirected");
    expect(refresh).not.toHaveBeenCalled();
    expect(navigate).toHaveBeenCalledWith("/login?next=%2Fcourses%2Fc1");
  });

  it("lets the error through when the caller opts out, or on the login page", async () => {
    const a = handler("supabase", false);
    await expect(a.h({ attempt: 0, redirect: false })).resolves.toBe("ignored");
    expect(a.navigate).not.toHaveBeenCalled();
    const b = handler("supabase", false, "/login?next=%2Fx");
    await expect(b.h({ attempt: 0, redirect: true })).resolves.toBe("ignored");
    expect(b.navigate).not.toHaveBeenCalled();
  });
});

describe("courseAccess", () => {
  const own = { is_demo: false };
  const demo = { is_demo: true };

  it("lets the dev user edit everything not explicitly locked", () => {
    expect(courseAccess(own, { status: "dev" })).toEqual({ demo: false, readOnly: false });
    expect(courseAccess({ can_edit: false }, { status: "dev" }).readOnly).toBe(true);
  });

  it("makes anything an anonymous visitor sees a read-only demo", () => {
    expect(courseAccess(undefined, { status: "anonymous" })).toEqual({ demo: true, readOnly: true });
    expect(courseAccess(own, { status: "anonymous" })).toEqual({ demo: true, readOnly: true });
  });

  it("keeps demo courses read-only for signed-in users unless the backend allows edits", () => {
    const user = { status: "signed_in" as const, userId: "u", email: "a@b.c" };
    expect(courseAccess(own, user)).toEqual({ demo: false, readOnly: false });
    expect(courseAccess(demo, user)).toEqual({ demo: true, readOnly: true });
    expect(courseAccess({ ...demo, can_edit: true }, user)).toEqual({ demo: true, readOnly: false });
  });

  it("stays read-only while the session loads", () => {
    expect(courseAccess(own, { status: "loading" }).readOnly).toBe(true);
  });

  it("treats courses listed in GET /me's demo ids as demos, in dev mode too", () => {
    const ids = new Set(["c-demo"]);
    expect(courseAccess({ id: "c-demo" }, { status: "dev" }, ids)).toEqual({ demo: true, readOnly: true });
    expect(courseAccess({ id: "c-mine" }, { status: "dev" }, ids)).toEqual({ demo: false, readOnly: false });
    const user = { status: "signed_in", userId: "u1", email: null } as const;
    expect(courseAccess({ id: "c-demo" }, user, ids)).toEqual({ demo: true, readOnly: true });
  });
});
