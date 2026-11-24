/**
 * Slide explanations: the choices on the Explain page and the side-by-side layout.
 *
 * An explanation slide cites the original slides it explains and records which pages it
 * fills in the explanation PDF. `pairRows` turns that into rows of
 * "original pages | explanation pages" for the side-by-side view.
 */
import type {
  ExplanationFormat,
  ExplanationSlide,
  ExplanationStyle,
  ExplanationSummary,
  Slide,
} from "./api";

export const STYLE_OPTIONS: { value: ExplanationStyle; label: string; hint: string }[] = [
  { value: "simple", label: "Simple, plain language", hint: "Everyday words and short sentences. Jargon is explained." },
  { value: "detailed", label: "Detailed, with examples", hint: "Step by step, with a worked example for each idea." },
  { value: "exam", label: "Exam-focused", hint: "What you need for the exam, and the usual mistakes." },
  { value: "beginner", label: "Beginner, assume nothing", hint: "Explains the background the slides take for granted." },
  { value: "custom", label: "My own way", hint: "Write how you want it explained." },
];

export const STYLE_LABELS: Record<ExplanationStyle, string> = Object.fromEntries(
  STYLE_OPTIONS.map((s) => [s.value, s.label]),
) as Record<ExplanationStyle, string>;

export const FORMAT_OPTIONS: { value: ExplanationFormat; label: string }[] = [
  { value: "pdf", label: "PDF" },
  { value: "html", label: "Web page (HTML)" },
  { value: "pptx", label: "PowerPoint" },
];

export const FORMAT_LABELS: Record<ExplanationFormat, string> = { pdf: "PDF", html: "HTML", pptx: "PowerPoint" };

export const MAX_INSTRUCTIONS = 1000;

export interface ExplainForm {
  documentId: string;
  style: ExplanationStyle;
  instructions: string;
  formats: ExplanationFormat[];
}

/** Why the form can't be sent yet, or null when it can. */
export function formProblem(form: ExplainForm): string | null {
  if (!form.documentId) return "Pick a slide file.";
  if (form.style === "custom" && !form.instructions.trim()) return "Write how you want the slides explained.";
  if (form.instructions.length > MAX_INSTRUCTIONS) return `Keep your instructions under ${MAX_INSTRUCTIONS} characters.`;
  if (form.formats.length === 0) return "Pick at least one format.";
  return null;
}

export function isActive(e: Pick<ExplanationSummary, "status">): boolean {
  return e.status === "queued" || e.status === "running";
}

export interface PairRow {
  index: number;
  slide: ExplanationSlide;
  /** Original slides this explains, in deck order. */
  sources: Slide[];
  /** Pages of the original PDF holding those slides, ascending, no repeats. */
  sourcePages: number[];
  /** Pages of the explanation PDF this slide fills. */
  explanationPages: number[];
}

export function pairRows(slides: readonly ExplanationSlide[], deck: readonly Slide[]): PairRow[] {
  const byId = new Map(deck.map((s) => [s.id, s]));
  return slides.map((slide, index) => {
    const sources = slide.slide_ids
      .map((id) => byId.get(id))
      .filter((s): s is Slide => Boolean(s))
      .sort((a, b) => a.number - b.number);
    const sourcePages = [...new Set(sources.map((s) => s.page))].sort((a, b) => a - b);
    const [first, last] = slide.pages.length >= 2 ? slide.pages : [slide.pages[0], slide.pages[0]];
    const explanationPages =
      first && last && last >= first ? Array.from({ length: last - first + 1 }, (_, i) => first + i) : [];
    return { index, slide, sources, sourcePages, explanationPages };
  });
}

/** "Explains slide 4" / "Explains slides 2, 3 and 7". */
export function sourcesLabel(numbers: readonly number[]): string {
  if (numbers.length === 0) return "";
  if (numbers.length === 1) return `Explains slide ${numbers[0]}`;
  return `Explains slides ${numbers.slice(0, -1).join(", ")} and ${numbers[numbers.length - 1]}`;
}

/** Save a downloaded file through a temporary link. */
export function saveBlob(blob: Blob, filename: string): void {
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(href), 10_000);
}
