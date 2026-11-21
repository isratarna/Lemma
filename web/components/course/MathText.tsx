"use client";

import katex from "katex";
import "katex/dist/katex.min.css";
import { useMemo } from "react";
import { splitMath } from "@/lib/math";

function renderTex(tex: string, display: boolean): string | null {
  try {
    return katex.renderToString(tex, {
      displayMode: display,
      throwOnError: false,
      // No \href, \url or \htmlClass: note text comes from a model.
      trust: false,
      strict: "ignore",
      output: "htmlAndMathml",
      maxExpand: 500,
      maxSize: 20,
    });
  } catch {
    return null;
  }
}

/** Text with `$...$` / `\(...\)` / `$$...$$` maths rendered by KaTeX. */
export function MathText({ text, className = "" }: { text: string; className?: string }) {
  const parts = useMemo(() => splitMath(text), [text]);
  return (
    <span className={className}>
      {parts.map((p, i) => {
        if (p.type === "text") return <span key={i}>{p.value}</span>;
        const html = renderTex(p.value, p.display);
        if (html === null) {
          return (
            <code key={i} className="font-mono text-[0.9em]">
              {p.value}
            </code>
          );
        }
        return p.display ? (
          <span key={i} className="my-1 block overflow-x-auto" dangerouslySetInnerHTML={{ __html: html }} />
        ) : (
          <span key={i} dangerouslySetInnerHTML={{ __html: html }} />
        );
      })}
    </span>
  );
}
