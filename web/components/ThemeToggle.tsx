"use client";

import { setThemePreference, useThemePreference, type ThemePreference } from "@/lib/theme";

const order: ThemePreference[] = ["system", "light", "dark"];
const labels: Record<ThemePreference, string> = {
  system: "System",
  light: "Light",
  dark: "Dark",
};

export function ThemeToggle() {
  const pref = useThemePreference();
  const next = order[(order.indexOf(pref) + 1) % order.length];
  return (
    <button
      type="button"
      onClick={() => setThemePreference(next)}
      className="rounded-md border border-line px-2.5 py-1 text-xs text-fg-muted hover:border-line-strong hover:text-fg"
      aria-label={`Theme: ${labels[pref]}. Switch to ${labels[next]}.`}
      title={`Theme: ${labels[pref]}`}
    >
      <span aria-hidden className="mr-1">
        {pref === "dark" ? "●" : pref === "light" ? "○" : "◐"}
      </span>
      {labels[pref]}
    </button>
  );
}
