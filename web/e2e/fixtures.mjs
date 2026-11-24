// Builds the test deck for the end-to-end run with pdf-lib: three one-slide
// landscape pages and one portrait handout page with four framed slides in a
// 2x2 grid (the backend splits it into four slides). 7 slides in all.
import { PDFDocument, StandardFonts, rgb } from "pdf-lib";

const LANDSCAPE = [792, 612];
const PORTRAIT = [612, 792];

export const SINGLE_SLIDES = [
  ["Conditional probability", ["P(A|B) = P(A and B) / P(B)", "Defined when P(B) > 0", "Shrinks the sample space to B"]],
  ["Bayes rule", ["Bayes rule inverts conditionals", "Posterior is likelihood times prior", "Normalise by the total probability"]],
  ["Independence", ["A and B are independent if P(A and B) = P(A) P(B)", "Conditional independence differs", "Pairwise is not mutual"]],
];

export const GRID_SLIDES = [
  ["Random variables", ["A random variable maps outcomes to numbers", "Discrete or continuous"]],
  ["Expectation", ["E[X] is the probability weighted average", "Linearity of expectation"]],
  ["Variance", ["Var(X) = E[X^2] - E[X]^2", "Standard deviation is its root"]],
  ["Bernoulli and binomial", ["Bernoulli trials with success p", "Binomial counts the successes"]],
];

export const SLIDE_COUNT = SINGLE_SLIDES.length + GRID_SLIDES.length;
/** Slide numbers on the grid page (page 3), for checking region deep links. */
export const GRID_SLIDE_NUMBERS = [3, 4, 5, 6];

function drawSlide(page, font, bold, x, y, scale, [title, lines]) {
  page.drawText(title, { x: x + 18 * scale, y: y - 40 * scale, size: 22 * scale, font: bold, color: rgb(0.1, 0.1, 0.1) });
  let cy = y - 74 * scale;
  for (const line of lines) {
    page.drawText(`- ${line}`, { x: x + 18 * scale, y: cy, size: 12 * scale, font, color: rgb(0.15, 0.15, 0.15) });
    cy -= 18 * scale;
  }
}

export async function buildDeck() {
  const pdf = await PDFDocument.create();
  pdf.setTitle("Lemma e2e deck");
  const font = await pdf.embedFont(StandardFonts.Helvetica);
  const bold = await pdf.embedFont(StandardFonts.HelveticaBold);

  // Pages 1-2: one slide each.
  for (const slide of SINGLE_SLIDES.slice(0, 2)) {
    const page = pdf.addPage(LANDSCAPE);
    drawSlide(page, font, bold, 0, LANDSCAPE[1], 1, slide);
  }

  // Page 3: a 2x2 handout with drawn frames (row-major).
  const page = pdf.addPage(PORTRAIT);
  page.drawText("Course handout", { x: 36, y: PORTRAIT[1] - 22, size: 8, font });
  const margin = 36;
  const gutter = 24;
  const cellW = (PORTRAIT[0] - 2 * margin - gutter) / 2;
  const cellH = cellW * 0.75;
  const top = margin + 20;
  GRID_SLIDES.forEach((slide, i) => {
    const r = Math.floor(i / 2);
    const c = i % 2;
    const x0 = margin + c * (cellW + gutter);
    const y0 = top + r * (cellH + gutter * 2); // from the top edge
    const yTop = PORTRAIT[1] - y0;
    page.drawRectangle({ x: x0, y: yTop - cellH, width: cellW, height: cellH, borderColor: rgb(0, 0, 0), borderWidth: 0.8 });
    drawSlide(page, font, bold, x0, yTop, 0.55, slide);
  });

  // Page 4: one more single slide.
  const last = pdf.addPage(LANDSCAPE);
  drawSlide(last, font, bold, 0, LANDSCAPE[1], 1, SINGLE_SLIDES[2]);

  return Buffer.from(await pdf.save());
}

/**
 * A short typed past paper: `year` and `kind` are in the cover text and the filename so the
 * backend can guess them. Questions use plain "1." / "(a)" numbering with [n marks].
 */
export const PAPER_QUESTIONS = 4; // leaf questions: 1, 2(a), 2(b), 3

export async function buildPaper({ year, kind }) {
  const pdf = await PDFDocument.create();
  const font = await pdf.embedFont(StandardFonts.Helvetica);
  const bold = await pdf.embedFont(StandardFonts.HelveticaBold);
  const page = pdf.addPage([612, 792]);
  const lines = [
    [`Probability ${kind} exam ${year}`, bold, 16],
    ["Answer all questions.", font, 11],
    ["", font, 11],
    ["1. [5 marks] A fair die is rolled twice. What is the probability that the sum is 7?", font, 11],
    ["", font, 11],
    ["2. Let A and B be events with P(A and B) = 0.2 and P(B) = 0.5.", font, 11],
    ["(a) [3 marks] State Bayes rule for P(A|B).", font, 11],
    ["(b) [4 marks] Compute P(A|B).", font, 11],
    ["", font, 11],
    ["3. [6 marks] A Bernoulli trial has success probability p = 0.3. Find E[X] and Var(X).", font, 11],
  ];
  let y = 740;
  for (const [text, f, size] of lines) {
    if (text) page.drawText(text, { x: 50, y, size, font: f });
    y -= size + 12;
  }
  return Buffer.from(await pdf.save());
}
