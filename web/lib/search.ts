/**
 * Search view helpers: query normalisation and snippet highlighting.
 */

export const MIN_QUERY_CHARS = 2;
export const MAX_QUERY_CHARS = 500;

/** Trimmed, whitespace-collapsed query, or "" if too short to send. */
export function normaliseQuery(raw: string): string {
  const q = raw.replace(/\s+/g, " ").trim().slice(0, MAX_QUERY_CHARS);
  return q.length >= MIN_QUERY_CHARS ? q : "";
}

/** Distinct words of the query worth highlighting (2+ characters), longest first. */
export function queryTerms(query: string): string[] {
  const words = query
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter((w) => w.length >= 2);
  return Array.from(new Set(words)).sort((a, b) => b.length - a.length);
}

export type SnippetPart = { text: string; match: boolean };

/** Split a snippet into plain and matching parts (case-insensitive, word prefixes). */
export function highlightSnippet(snippet: string, query: string): SnippetPart[] {
  const terms = queryTerms(query);
  if (!snippet) return [];
  if (terms.length === 0) return [{ text: snippet, match: false }];
  const escaped = terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const re = new RegExp(`(?<![\\p{L}\\p{N}])(${escaped.join("|")})`, "giu");
  const parts: SnippetPart[] = [];
  let last = 0;
  for (const m of snippet.matchAll(re)) {
    const start = m.index ?? 0;
    if (start > last) parts.push({ text: snippet.slice(last, start), match: false });
    parts.push({ text: m[0], match: true });
    last = start + m[0].length;
  }
  if (last < snippet.length) parts.push({ text: snippet.slice(last), match: false });
  return parts;
}

/** Score 0..1 -> "82%" relevance text. */
export function formatScore(score: number): string {
  if (!Number.isFinite(score)) return "0%";
  return `${Math.round(Math.min(1, Math.max(0, score)) * 100)}%`;
}
