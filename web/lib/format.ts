/** Small display formatters shared by the course workspace. */

const PURPOSE_LABELS: Record<string, string> = {
  ocr: "OCR",
  topics: "Topics",
  embed: "Embeddings",
  embed_query: "Search queries",
  notes: "Study notes",
  study_notes: "Study notes",
  generate_notes: "Study notes",
};

const JOB_LABELS: Record<string, string> = {
  ingest_document: "Slide processing",
  rebuild_topics: "Topics",
  generate_notes: "Study notes",
};

function humanise(key: string): string {
  const words = key.replace(/[_-]+/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : key;
}

export const purposeLabel = (p: string) => PURPOSE_LABELS[p] ?? humanise(p);
export const jobKindLabel = (k: string) => JOB_LABELS[k] ?? humanise(k);

/** $0 -> "$0.00", tiny amounts keep 4 decimals so they don't read as free. */
export function formatUsd(v: number): string {
  if (!Number.isFinite(v) || v <= 0) return "$0.00";
  if (v < 0.01) return `$${v.toFixed(4)}`;
  return `$${v.toFixed(2)}`;
}

export function formatCount(n: number): string {
  if (!Number.isFinite(n)) return "0";
  if (Math.abs(n) >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
  if (Math.abs(n) >= 10_000) return `${(n / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  return n.toLocaleString("en-US");
}

export function formatSeconds(s: number): string {
  if (!Number.isFinite(s) || s <= 0) return "0 s";
  if (s < 10) return `${s.toFixed(1)} s`;
  if (s < 120) return `${Math.round(s)} s`;
  const m = Math.floor(s / 60);
  const rest = Math.round(s % 60);
  return rest ? `${m} min ${rest} s` : `${m} min`;
}
