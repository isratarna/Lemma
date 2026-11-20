"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { loginHref } from "@/lib/auth-config";
import { useAuth } from "@/lib/auth-state";

/** "Demo course: sign in to upload your own", shown on read-only demo courses. */
export function DemoBanner({ compact = false }: { compact?: boolean }) {
  const auth = useAuth();
  const pathname = usePathname();
  const search = useSearchParams();
  const here = `${pathname}${search.size ? `?${search}` : ""}`;
  const anonymous = auth.status === "anonymous";
  return (
    <div
      role="note"
      aria-label="Demo course"
      className={`flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-md border border-accent/25 bg-accent-soft text-sm ${
        compact ? "px-3 py-1.5" : "px-4 py-3"
      }`}
    >
      <p>
        <span className="font-medium">Demo course:</span>{" "}
        {anonymous ? "sign in to upload your own." : "read-only. Create your own course to upload and edit."}
        {!compact && <span className="text-fg-muted"> You can read everything here; editing is turned off.</span>}
      </p>
      {anonymous && (
        <Link
          href={loginHref(here)}
          className="shrink-0 rounded-md bg-accent px-3 py-1 text-sm font-medium text-accent-fg hover:bg-accent-hover"
        >
          Sign in
        </Link>
      )}
    </div>
  );
}
