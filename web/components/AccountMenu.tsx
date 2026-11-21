"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import { loginHref } from "@/lib/auth-config";
import { signOut, useAuth } from "@/lib/auth-state";

/** Header account control: "Sign in" for visitors, a menu with sign-out once signed in. */
export function AccountMenu() {
  const auth = useAuth();
  const pathname = usePathname();

  if (auth.status === "dev") return null;
  if (auth.status === "loading") return <span aria-hidden className="inline-block h-7 w-16" />;
  if (auth.status === "anonymous") {
    if (pathname === "/login" || pathname.startsWith("/auth/")) return null;
    return (
      <Link
        href={loginHref(pathname)}
        className="rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-accent-fg hover:bg-accent-hover"
      >
        Sign in
      </Link>
    );
  }
  return <SignedInMenu email={auth.email} />;
}

function SignedInMenu({ email }: { email: string | null }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const menuId = useId();
  const wrapRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const firstItemRef = useRef<HTMLButtonElement>(null);
  const name = email ?? "Your account";
  const initial = (email?.trim()[0] ?? "?").toUpperCase();

  useEffect(() => {
    if (!open) return;
    firstItemRef.current?.focus();
    const onDown = (e: PointerEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        buttonRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  async function doSignOut() {
    setBusy(true);
    try {
      await signOut();
    } finally {
      setBusy(false);
      setOpen(false);
      router.push("/");
    }
  }

  return (
    <div ref={wrapRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        aria-label={`Account: ${name}`}
        onClick={() => setOpen((o) => !o)}
        className="flex items-center gap-2 rounded-md border border-line px-1.5 py-0.5 text-xs text-fg-muted hover:border-line-strong hover:text-fg"
      >
        <span
          aria-hidden
          className="flex h-5 w-5 items-center justify-center rounded-full bg-accent-soft text-[11px] font-semibold text-accent"
        >
          {initial}
        </span>
        <span className="hidden max-w-40 truncate sm:inline">{name}</span>
      </button>
      {open && (
        <div
          id={menuId}
          role="menu"
          aria-label="Account"
          className="absolute right-0 z-40 mt-1.5 w-56 rounded-md border border-line bg-surface p-1 text-sm shadow-lg"
        >
          <p className="truncate px-2.5 py-1.5 text-xs text-fg-muted" title={name}>
            Signed in as <span className="text-fg">{name}</span>
          </p>
          <div className="my-1 border-t border-line" />
          <button
            ref={firstItemRef}
            type="button"
            role="menuitem"
            onClick={() => void doSignOut()}
            disabled={busy}
            className="w-full rounded px-2.5 py-1.5 text-left hover:bg-surface-muted disabled:opacity-50"
          >
            {busy ? "Signing out…" : "Sign out"}
          </button>
        </div>
      )}
    </div>
  );
}
