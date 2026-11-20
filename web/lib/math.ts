/**
 * Split note text into plain text and TeX maths, for KaTeX.
 *
 * Recognised delimiters: `$$...$$` and `\[...\]` (display), `\(...\)` and
 * `$...$` (inline). A single `$` only opens maths when the next character isn't
 * a space and it is closed by a `$` that isn't preceded by a space or followed
 * by a digit, so prices such as "$5 and $10" stay text. `\$` is a literal dollar.
 */

export type MathSegment =
  | { type: "text"; value: string }
  | { type: "math"; value: string; display: boolean };

const MAX_MATH_CHARS = 2000;

function pushText(out: MathSegment[], value: string) {
  if (!value) return;
  const last = out[out.length - 1];
  if (last && last.type === "text") last.value += value;
  else out.push({ type: "text", value });
}

export function splitMath(input: string): MathSegment[] {
  const out: MathSegment[] = [];
  let i = 0;
  let text = "";
  const flush = () => {
    pushText(out, text);
    text = "";
  };

  while (i < input.length) {
    const ch = input[i];
    const next = input[i + 1];

    if (ch === "\\" && next === "$") {
      text += "$";
      i += 2;
      continue;
    }

    // Paired delimiters: $$..$$, \[..\], \(..\)
    const pairs: [string, string, boolean][] = [
      ["$$", "$$", true],
      ["\\[", "\\]", true],
      ["\\(", "\\)", false],
    ];
    let matched = false;
    for (const [open, close, display] of pairs) {
      if (input.startsWith(open, i)) {
        const end = input.indexOf(close, i + open.length);
        const body = end === -1 ? "" : input.slice(i + open.length, end);
        if (end !== -1 && body.trim() && body.length <= MAX_MATH_CHARS) {
          flush();
          out.push({ type: "math", value: body.trim(), display });
          i = end + close.length;
          matched = true;
        }
        break;
      }
    }
    if (matched) continue;

    if (ch === "$" && next !== "$" && next !== undefined && !/\s/.test(next)) {
      let j = i + 1;
      let end = -1;
      while (j < input.length && j - i <= MAX_MATH_CHARS) {
        if (input[j] === "\\") {
          j += 2;
          continue;
        }
        if (input[j] === "\n" && input[j + 1] === "\n") break;
        if (input[j] === "$") {
          const before = input[j - 1];
          const after = input[j + 1];
          if (!/\s/.test(before) && !(after !== undefined && /\d/.test(after))) end = j;
          break;
        }
        j++;
      }
      if (end !== -1) {
        flush();
        out.push({ type: "math", value: input.slice(i + 1, end), display: false });
        i = end + 1;
        continue;
      }
    }

    text += ch;
    i++;
  }
  flush();
  return out;
}

export function hasMath(input: string): boolean {
  return splitMath(input).some((s) => s.type === "math");
}
