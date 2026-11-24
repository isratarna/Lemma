import type { ButtonHTMLAttributes, ReactNode } from "react";

type Variant = "primary" | "secondary" | "ghost";

const variants: Record<Variant, string> = {
  primary:
    "bg-accent text-accent-fg hover:bg-accent-hover disabled:opacity-50 border border-transparent",
  secondary:
    "bg-surface text-fg border border-line hover:border-line-strong hover:bg-surface-muted disabled:opacity-50",
  ghost: "text-fg hover:bg-surface-muted border border-transparent disabled:opacity-40",
};

export function Button({
  variant = "secondary",
  className = "",
  type = "button",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return (
    <button
      type={type}
      className={`inline-flex items-center justify-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition-colors disabled:cursor-not-allowed ${variants[variant]} ${className}`}
      {...props}
    />
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <span role="status" className="inline-flex items-center gap-2 text-sm text-fg-muted">
      <span
        aria-hidden
        className="h-4 w-4 animate-spin rounded-full border-2 border-line-strong border-t-accent"
      />
      {label}…
    </span>
  );
}

export function ErrorMessage({
  children,
  onRetry,
}: {
  children: ReactNode;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-danger/30 bg-danger-soft px-4 py-3 text-sm text-danger"
    >
      <span>{children}</span>
      {onRetry && (
        <Button variant="secondary" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed border-line-strong px-6 py-10 text-center">
      <p className="font-medium">{title}</p>
      {children && <div className="mt-1 text-sm text-fg-muted">{children}</div>}
    </div>
  );
}

export function formatDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

/** Determinate progress bar (0..1). Indeterminate when `value` is null. */
export function ProgressBar({
  value,
  label,
  tone = "accent",
  className = "",
}: {
  value: number | null;
  label: string;
  tone?: "accent" | "danger";
  className?: string;
}) {
  const pct = value === null ? null : Math.round(Math.min(1, Math.max(0, value)) * 100);
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct ?? undefined}
      aria-valuetext={pct === null ? "Waiting to start" : `${pct}%`}
      className={`relative h-1.5 w-full overflow-hidden rounded-full bg-surface-muted ${className}`}
    >
      <div
        className={`h-full rounded-full transition-[width] duration-500 ${
          tone === "danger" ? "bg-danger" : "bg-accent"
        } ${pct === null ? "progress-indeterminate w-1/3" : ""}`}
        style={pct === null ? undefined : { width: `${Math.max(pct, 3)}%` }}
      />
    </div>
  );
}

export function Notice({
  tone = "info",
  children,
  className = "",
}: {
  tone?: "info" | "warning";
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={`rounded-md border px-4 py-3 text-sm ${
        tone === "warning"
          ? "border-warning/30 bg-warning-soft text-fg"
          : "border-accent/25 bg-accent-soft text-fg"
      } ${className}`}
    >
      {children}
    </div>
  );
}

export type BadgeTone = "neutral" | "success" | "danger" | "warning" | "accent";

const badgeTones: Record<BadgeTone, string> = {
  neutral: "bg-surface-muted text-fg-muted",
  success: "bg-surface-muted text-success",
  danger: "bg-danger-soft text-danger",
  warning: "bg-warning-soft text-warning",
  accent: "bg-accent-soft text-accent",
};

/** A small status pill. Always carries text (and usually a mark), never colour alone. */
export function Badge({
  tone = "neutral",
  children,
  className = "",
  title,
}: {
  tone?: BadgeTone;
  children: ReactNode;
  className?: string;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs whitespace-nowrap ${badgeTones[tone]} ${className}`}
    >
      {children}
    </span>
  );
}

/** Shared classes for text inputs, selects and textareas. */
export const inputClass =
  "w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm text-fg placeholder:text-fg-muted/70 disabled:opacity-60";

/** Segmented (tab-like) control classes. */
export const segmentedGroup = "inline-flex flex-wrap rounded-md border border-line bg-surface p-0.5";
export const segmentedItem = (active: boolean) =>
  `rounded px-3 py-1 text-sm ${active ? "bg-accent-soft font-medium text-fg" : "text-fg-muted hover:text-fg"}`;
