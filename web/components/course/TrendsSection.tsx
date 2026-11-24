"use client";

import Link from "next/link";
import { api, errorMessage, type Backtest, type Trends } from "@/lib/api";
import {
  DIRECTION_GLYPH,
  DIRECTION_LABEL,
  backtestCaption,
  backtestNumbers,
  chartRows,
  likelyNext,
  sharePercent,
} from "@/lib/trends";
import { useResource } from "@/lib/useResource";
import { EmptyState, ErrorMessage, Notice, Spinner } from "@/components/ui";
import { SectionHeader, useWorkspace } from "./CourseWorkspace";

export function TrendsSection() {
  const { courseId, docs, readyKey } = useWorkspace();
  const pastKey = (docs.data ?? [])
    .filter((d) => d.kind === "past_paper")
    .map((d) => `${d.id}:${d.status}`)
    .join(",");
  const trends = useResource<Trends>(`trends:${courseId}:${pastKey}:${readyKey}`, (signal) =>
    api.getTrends(courseId, { signal }),
  );
  const backtest = useResource<Backtest>(trends.data ? `backtest:${courseId}:${pastKey}` : null, (signal) =>
    api.getBacktest(courseId, 3, { signal }),
  );

  return (
    <div className="space-y-8">
      <SectionHeader
        title="Exam trends"
        description="Which topics come up most in your past papers, how many marks they're worth, and which are likely in the next exam. Recent papers count for more."
      />

      {trends.error && !trends.data ? (
        <ErrorMessage onRetry={trends.reload}>{errorMessage(trends.error, "Couldn't load trends.")}</ErrorMessage>
      ) : !trends.data ? (
        <Spinner label="Loading trends" />
      ) : trends.data.n_papers === 0 || trends.data.topics.length === 0 ? (
        <>
          <EmptyState title="No trends yet">
            Trends come from your past papers.{" "}
            <Link href={`/courses/${encodeURIComponent(courseId)}#add-files`} className="text-accent underline underline-offset-2">
              Add a few old exams
            </Link>{" "}
            (two or more works best), then check each one has the right year on the{" "}
            <Link href={`/courses/${encodeURIComponent(courseId)}/papers`} className="text-accent underline underline-offset-2">
              Past papers
            </Link>{" "}
            page.
          </EmptyState>
          <Skipped trends={trends.data} courseId={courseId} />
        </>
      ) : (
        <>
          <Skipped trends={trends.data} courseId={courseId} />
          <MarksChart trends={trends.data} />
          <LikelyNext trends={trends.data} />
          <BacktestPanel state={backtest} />
        </>
      )}
    </div>
  );
}

function Skipped({ trends, courseId }: { trends: Trends; courseId: string }) {
  if (trends.papers_skipped.length === 0) return null;
  return (
    <Notice tone="warning">
      <p className="font-medium">
        {trends.papers_skipped.length} {trends.papers_skipped.length === 1 ? "paper is" : "papers are"} left out of the
        trends
      </p>
      <ul className="mt-1 list-disc pl-5 text-fg-muted">
        {trends.papers_skipped.map((s) => (
          <li key={s.document_id}>
            {s.filename}: {s.reason}
          </li>
        ))}
      </ul>
      <p className="mt-1 text-fg-muted">
        Set the year on the{" "}
        <Link href={`/courses/${encodeURIComponent(courseId)}/papers`} className="text-accent underline underline-offset-2">
          Papers
        </Link>{" "}
        page to include a paper.
      </p>
    </Notice>
  );
}

function Sparkline({ values }: { values: number[] }) {
  if (values.length < 2) return <span aria-hidden className="inline-block w-16" />;
  const w = 64;
  const h = 20;
  const max = Math.max(...values, 0.0001);
  const pts = values.map((v, i) => [(i / (values.length - 1)) * (w - 4) + 2, h - 2 - (v / max) * (h - 4)] as const);
  const last = pts[pts.length - 1];
  return (
    <svg aria-hidden width={w} height={h} viewBox={`0 0 ${w} ${h}`} className="shrink-0 text-fg-muted">
      <polyline
        points={pts.map((p) => p.join(",")).join(" ")}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
      <circle cx={last[0]} cy={last[1]} r="2.25" fill="var(--accent)" />
    </svg>
  );
}

function MarksChart({ trends }: { trends: Trends }) {
  const rows = chartRows(trends);
  const mapped = Math.round((1 - trends.unmapped_marks_share) * 100);
  return (
    <section aria-labelledby="marks-heading" className="space-y-3">
      <div>
        <h3 id="marks-heading" className="text-base font-semibold">
          Share of marks by topic
        </h3>
        <p className="text-sm text-fg-muted">
          Across {trends.n_papers} {trends.n_papers === 1 ? "paper" : "papers"} and {trends.total_marks} marks.
          {trends.unmapped_marks_share > 0.01 && ` ${mapped}% of marks are mapped to a topic; the rest are not shown.`}
        </p>
      </div>
      <figure className="rounded-lg border border-line bg-surface px-4 py-3">
        <figcaption className="sr-only">
          Bar chart of each topic&apos;s share of all past-paper marks, with its trend. The same numbers are in the
          data table below.
        </figcaption>
        <div
          aria-hidden
          className="mb-2 hidden grid-cols-[minmax(0,12rem)_minmax(0,1fr)_5.5rem_4.5rem] gap-3 text-[11px] text-fg-muted sm:grid"
        >
          <span>Topic</span>
          <span>Share of all marks</span>
          <span>Trend</span>
          <span>By sitting</span>
        </div>
        <ol className="space-y-2.5" data-testid="marks-chart">
          {rows.map((r) => (
            <li
              key={r.topicId}
              data-direction={r.direction}
              className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 sm:grid-cols-[minmax(0,12rem)_minmax(0,1fr)_5.5rem_4.5rem]"
            >
              <span className="col-span-2 min-w-0 text-sm sm:col-span-1">{r.name}</span>
              <span className="flex min-w-0 items-center gap-2">
                <span aria-hidden className="h-3 min-w-px flex-1">
                  <span
                    className="block h-full rounded-r-sm bg-accent"
                    style={{ width: `${Math.max(r.bar * 100, r.share > 0 ? 1 : 0)}%` }}
                  />
                </span>
                <span className="w-10 shrink-0 text-right text-sm tabular-nums">{sharePercent(r.share)}</span>
              </span>
              <span className="text-sm whitespace-nowrap">
                <span aria-hidden className="mr-1 inline-block w-4 text-center">
                  {DIRECTION_GLYPH[r.direction]}
                </span>
                {DIRECTION_LABEL[r.direction]}
              </span>
              <span className="hidden sm:block">
                <Sparkline values={r.series} />
              </span>
            </li>
          ))}
        </ol>
        <details className="mt-4 text-sm">
          <summary className="cursor-pointer text-fg-muted hover:text-fg">Show as a table</summary>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full min-w-[28rem] text-left text-sm">
              <caption className="sr-only">Marks by topic</caption>
              <thead className="text-xs text-fg-muted">
                <tr>
                  <th scope="col" className="py-1 pr-3 font-medium">
                    Topic
                  </th>
                  <th scope="col" className="py-1 pr-3 text-right font-medium">
                    Marks
                  </th>
                  <th scope="col" className="py-1 pr-3 text-right font-medium">
                    Share
                  </th>
                  <th scope="col" className="py-1 pr-3 text-right font-medium">
                    Papers
                  </th>
                  <th scope="col" className="py-1 font-medium">
                    Trend
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.topicId} className="border-t border-line">
                    <th scope="row" className="py-1 pr-3 font-normal">
                      {r.name}
                    </th>
                    <td className="py-1 pr-3 text-right tabular-nums">{r.marks}</td>
                    <td className="py-1 pr-3 text-right tabular-nums">{sharePercent(r.share)}</td>
                    <td className="py-1 pr-3 text-right tabular-nums">
                      {r.papersWith} of {trends.n_papers}
                    </td>
                    <td className="py-1">{DIRECTION_LABEL[r.direction]}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
        <p className="mt-3 text-xs text-fg-muted">
          Trend compares a topic&apos;s share in recent papers with earlier ones (half-life {trends.half_life_sittings}{" "}
          sittings). With few papers a trend can flip from one paper to the next.
        </p>
      </figure>
    </section>
  );
}

function LikelyNext({ trends }: { trends: Trends }) {
  const rows = likelyNext(trends, 6);
  if (rows.length === 0) return null;
  return (
    <section aria-labelledby="likely-heading" className="space-y-3">
      <div>
        <h3 id="likely-heading" className="text-base font-semibold">
          Likely next exam
        </h3>
        <p className="text-sm text-fg-muted">
          Topics ranked by how often, how recently and how heavily they were examined. It is a ranking, not a
          probability.
        </p>
      </div>
      <ol className="divide-y divide-line rounded-lg border border-line bg-surface" data-testid="likely-next">
        {rows.map((r) => (
          <li key={r.topicId} className="flex items-start gap-3 px-4 py-3">
            <span className="w-5 shrink-0 pt-0.5 text-right text-sm tabular-nums text-fg-muted">{r.rank}.</span>
            <div className="min-w-0 flex-1">
              <p className="font-medium">{r.name}</p>
              <p className="text-xs text-fg-muted">{r.reason}</p>
              <div aria-hidden className="mt-1.5 h-1.5 w-full max-w-xs overflow-hidden rounded-full bg-surface-muted">
                <div className="h-full rounded-full bg-accent" style={{ width: `${Math.round(r.relative * 100)}%` }} />
              </div>
            </div>
            <span className="shrink-0 text-xs tabular-nums text-fg-muted">
              <span className="sr-only">Relative score </span>
              {Math.round(r.relative * 100)}
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function BacktestPanel({ state }: { state: ReturnType<typeof useResource<Backtest>> }) {
  return (
    <section aria-labelledby="backtest-heading" className="space-y-3">
      <h3 id="backtest-heading" className="text-base font-semibold">
        How well does the ranking predict an exam?
      </h3>
      {state.error && !state.data ? (
        <p className="text-sm text-fg-muted">
          The backtest isn&apos;t available yet: {errorMessage(state.error, "it could not be run.")}
        </p>
      ) : !state.data ? (
        <Spinner label="Running backtest" />
      ) : (
        <BacktestBody bt={state.data} />
      )}
    </section>
  );
}

function BacktestBody({ bt }: { bt: Backtest }) {
  const n = backtestNumbers(bt);
  const bars = [
    { key: "model", label: "Lemma's ranking", value: bt.mean_precision, fill: "bg-accent" },
    { key: "baseline", label: "Most marks overall", value: bt.baseline_mean_precision, fill: "bg-fg-muted" },
    { key: "random", label: "Random topics", value: bt.random_mean_precision, fill: "bg-line-strong" },
  ];
  return (
    <figure className="rounded-lg border border-line bg-surface px-4 py-3" data-testid="backtest">
      <figcaption className="text-sm text-fg-muted">
        Precision in the top {bt.k} topics, averaged over {n.folds} held-out {n.folds === 1 ? "paper" : "papers"}
      </figcaption>
      {n.folds > 0 && (
        <ul className="mt-3 space-y-2">
          {bars.map((b) => (
            <li key={b.key} className="grid grid-cols-[8.5rem_minmax(0,1fr)_3rem] items-center gap-3 text-sm sm:grid-cols-[10rem_minmax(0,1fr)_3rem]">
              <span>{b.label}</span>
              <span aria-hidden className="h-3 overflow-hidden rounded-r-sm bg-surface-muted">
                <span className={`block h-full ${b.fill}`} style={{ width: `${Math.round(b.value * 100)}%` }} />
              </span>
              <span className="text-right tabular-nums">{Math.round(b.value * 100)}%</span>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-3 text-sm" data-testid="backtest-caption">
        {backtestCaption(bt)}
      </p>
      {bt.folds.length > 0 && (
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer text-fg-muted hover:text-fg">Each held-out paper</summary>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full min-w-[26rem] text-left text-sm">
              <caption className="sr-only">Backtest result for each held-out paper</caption>
              <thead className="text-xs text-fg-muted">
                <tr>
                  <th scope="col" className="py-1 pr-3 font-medium">Paper</th>
                  <th scope="col" className="py-1 pr-3 text-right font-medium">Trained on</th>
                  <th scope="col" className="py-1 pr-3 text-right font-medium">Hits</th>
                  <th scope="col" className="py-1 font-medium">Predicted</th>
                </tr>
              </thead>
              <tbody>
                {bt.folds.map((f) => (
                  <tr key={f.held_out_document_id} className="border-t border-line align-top">
                    <th scope="row" className="py-1 pr-3 font-normal">{f.year} · {f.filename}</th>
                    <td className="py-1 pr-3 text-right tabular-nums">{f.train_papers}</td>
                    <td className="py-1 pr-3 text-right tabular-nums">{f.hits} of {bt.k}</td>
                    <td className="py-1 text-fg-muted">
                      {f.predicted.map((id) => bt.topic_names[id] ?? "?").join(", ")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </figure>
  );
}
