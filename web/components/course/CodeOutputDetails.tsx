"use client";

import { useId } from "react";

/**
 * Collapsible disclosure showing the Python verification script and sandbox
 * stdout/stderr produced independently of the candidate answer.
 */
export function CodeOutputDetails({
  program,
  output,
  method,
  attempts,
  summary = "Verification code & output",
}: {
  program?: string | null;
  output?: string | null;
  method?: string | null;
  attempts?: number | null;
  summary?: string;
}) {
  const codeId = useId();
  const outId = useId();
  if (!program && !output && !method) return null;

  return (
    <details className="rounded-md border border-line bg-surface p-2.5 text-xs" data-testid="verifier-code-details">
      <summary className="cursor-pointer font-medium text-accent select-none hover:underline">
        {summary}
        {attempts && attempts > 1 ? ` (${attempts} sandbox attempts)` : ""}
      </summary>
      <div className="mt-2.5 space-y-2.5 border-t border-line pt-2.5">
        {method && (
          <p className="text-fg-muted">
            <span className="font-medium text-fg">Method: </span>
            {method}
          </p>
        )}
        {program && (
          <figure className="space-y-1">
            <figcaption id={codeId} className="font-medium text-fg-muted">
              Python script (written without seeing the candidate answer)
            </figcaption>
            <pre
              role="region"
              aria-labelledby={codeId}
              tabIndex={0}
              className="max-h-56 overflow-auto rounded bg-surface-muted p-2 font-mono text-[11px] leading-relaxed text-fg"
            >
              <code className="language-python">{program}</code>
            </pre>
          </figure>
        )}
        {output && (
          <figure className="space-y-1">
            <figcaption id={outId} className="font-medium text-fg-muted">
              Sandbox output
            </figcaption>
            <pre
              role="region"
              aria-labelledby={outId}
              tabIndex={0}
              className="max-h-36 overflow-auto rounded bg-surface-muted p-2 font-mono text-[11px] leading-relaxed text-fg"
            >
              <code>{output}</code>
            </pre>
          </figure>
        )}
      </div>
    </details>
  );
}
