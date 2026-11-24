"use client";

import { errorMessage } from "@/lib/api";
import { formatCount, formatSeconds, formatUsd, jobKindLabel, purposeLabel } from "@/lib/format";
import { useWorkspace } from "./CourseWorkspace";

/** AI cost / token / processing-time summary for the course, collapsed by default (most students never need it). */
export function UsagePanel({ className = "" }: { className?: string }) {
  const { usage } = useWorkspace();
  const data = usage.data;
  const processing = data ? Object.entries(data.processing) : [];
  const tokens = data ? data.total.input_tokens + data.total.output_tokens : 0;

  return (
    <details aria-label="AI usage" className={`group/usage text-sm ${className}`}>
      <summary className="flex cursor-pointer list-none items-baseline justify-between gap-2 rounded px-3 py-1 text-xs text-fg-muted hover:bg-surface-muted hover:text-fg">
        <span>
          <span aria-hidden className="mr-1 inline-block transition-transform group-open/usage:rotate-90">▸</span>
          AI usage{data ? ` · ${formatUsd(data.total.cost_usd)}` : ""}
        </span>
      </summary>
      <div className="mt-1 flex justify-end">
        <button
          type="button"
          onClick={usage.reload}
          className="rounded px-1 text-xs text-fg-muted hover:bg-surface-muted hover:text-fg"
          aria-label="Refresh AI usage"
        >
          Refresh
        </button>
      </div>
      {usage.error && !data ? (
        <p className="mt-2 text-xs text-danger">{errorMessage(usage.error, "Couldn't load usage.")}</p>
      ) : !data ? (
        <p className="mt-2 text-xs text-fg-muted">Loading…</p>
      ) : (
        <div className="mt-2 rounded-lg border border-line bg-surface p-3">
          <dl className="grid grid-cols-2 gap-x-3 gap-y-2">
            <div>
              <dt className="text-xs text-fg-muted">Cost</dt>
              <dd className="font-medium tabular-nums">{formatUsd(data.total.cost_usd)}</dd>
            </div>
            <div>
              <dt className="text-xs text-fg-muted">Tokens</dt>
              <dd className="font-medium tabular-nums" title={`${data.total.input_tokens.toLocaleString()} in, ${data.total.output_tokens.toLocaleString()} out`}>
                {formatCount(tokens)}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-fg-muted">Calls</dt>
              <dd className="tabular-nums">
                {formatCount(data.total.calls)}
                {data.total.cache_hits > 0 && (
                  <span className="text-xs text-fg-muted"> ({formatCount(data.total.cache_hits)} cached)</span>
                )}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-fg-muted">Processing</dt>
              <dd className="tabular-nums">
                {formatSeconds(processing.reduce((sum, [, v]) => sum + v.seconds, 0))}
              </dd>
            </div>
          </dl>

          {(data.by_purpose.length > 0 || processing.length > 0) && (
            <details className="group mt-3 border-t border-line pt-2">
              <summary className="cursor-pointer text-xs text-fg-muted hover:text-fg">Breakdown</summary>
              {data.by_purpose.length > 0 && (
                <table className="mt-2 w-full text-xs">
                  <caption className="sr-only">AI usage by purpose</caption>
                  <thead>
                    <tr className="text-left text-fg-muted">
                      <th scope="col" className="py-1 font-normal">Purpose</th>
                      <th scope="col" className="py-1 text-right font-normal">Tokens</th>
                      <th scope="col" className="py-1 text-right font-normal">Cost</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.by_purpose.map((p) => (
                      <tr key={p.purpose} className="border-t border-line/60">
                        <th scope="row" className="py-1 text-left font-normal">
                          {purposeLabel(p.purpose)}
                          <span className="text-fg-muted"> · {formatCount(p.calls)}</span>
                        </th>
                        <td className="py-1 text-right tabular-nums">
                          {formatCount(p.input_tokens + p.output_tokens)}
                        </td>
                        <td className="py-1 text-right tabular-nums">{formatUsd(p.cost_usd)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {processing.length > 0 && (
                <dl className="mt-2 space-y-0.5 text-xs">
                  {processing.map(([kind, v]) => (
                    <div key={kind} className="flex justify-between gap-2">
                      <dt className="text-fg-muted">{jobKindLabel(kind)}</dt>
                      <dd className="tabular-nums">
                        {formatSeconds(v.seconds)}
                        <span className="text-fg-muted">
                          {" "}
                          · {v.jobs} {v.jobs === 1 ? "run" : "runs"}
                        </span>
                      </dd>
                    </div>
                  ))}
                </dl>
              )}
            </details>
          )}
        </div>
      )}
    </details>
  );
}
