import { describe, expect, it } from "vitest";
import type { Stroke } from "./api";
import {
  PAD_REFERENCE_WIDTH,
  denormalisePoint,
  denormalisePoints,
  eraseAt,
  hasRealPressure,
  normalisePoint,
  normalisePoints,
  outlineToSvgPath,
  pressureFromPointer,
  sizeToPixels,
  strokeHitTest,
} from "./strokes";

const pad = { width: 200, height: 500 };

describe("normalise / denormalise", () => {
  it("maps pad pixels to 0..1 and back", () => {
    const n = normalisePoint([50, 125, 0.7], pad);
    expect(n).toEqual([0.25, 0.25, 0.7]);
    expect(denormalisePoint(n, pad)).toEqual([50, 125, 0.7]);
  });

  it("clamps points outside the pad and bad pressure", () => {
    expect(normalisePoint([-10, 600, 1.5], pad)).toEqual([0, 1, 1]);
    expect(normalisePoint([Number.NaN, 10, -1], pad)).toEqual([0, 0.02, 0]);
  });

  it("rounds to keep payloads small", () => {
    const [x, y, p] = normalisePoint([1 / 3, 2 / 3, 0.123456], { width: 1, height: 1 });
    expect(x).toBe(0.3333);
    expect(y).toBe(0.6667);
    expect(p).toBe(0.12);
  });

  it("rescales with the pad: same stroke at 2x zoom lands at 2x pixels", () => {
    const stored = normalisePoints(
      [
        [10, 20, 0.5],
        [100, 400, 0.5],
      ],
      pad,
    );
    const zoomed = denormalisePoints(stored, { width: 400, height: 1000 });
    expect(zoomed).toEqual([
      [20, 40, 0.5],
      [200, 800, 0.5],
    ]);
  });

  it("drops consecutive duplicate points created by rounding", () => {
    const out = normalisePoints(
      [
        [10, 10, 0.5],
        [10.000001, 10, 0.5],
        [20, 10, 0.5],
      ],
      pad,
    );
    expect(out).toHaveLength(2);
  });

  it("guards against a zero-size pad", () => {
    expect(normalisePoint([5, 5, 0.5], { width: 0, height: 0 })).toEqual([1, 1, 0.5]);
  });
});

describe("brush size and pressure", () => {
  it("scales size relative to the reference width", () => {
    expect(sizeToPixels(4, PAD_REFERENCE_WIDTH)).toBe(4);
    expect(sizeToPixels(4, PAD_REFERENCE_WIDTH / 2)).toBe(2);
  });

  it("detects constant (mouse) vs varying (pen) pressure", () => {
    expect(
      hasRealPressure([
        [0, 0, 0.5],
        [1, 1, 0.5],
      ]),
    ).toBe(false);
    expect(
      hasRealPressure([
        [0, 0, 0.2],
        [1, 1, 0.6],
      ]),
    ).toBe(true);
    expect(hasRealPressure([[0, 0, 0.3]])).toBe(false);
  });

  it("only trusts pressure from pens", () => {
    expect(pressureFromPointer("pen", 0.8)).toBe(0.8);
    expect(pressureFromPointer("pen", 0)).toBe(0.5);
    expect(pressureFromPointer("mouse", 0.5)).toBe(0.5);
    expect(pressureFromPointer("touch", 1)).toBe(0.5);
  });
});

describe("eraser hit-testing", () => {
  const horizontal: Stroke = {
    points: [
      [0.1, 0.5, 0.5],
      [0.9, 0.5, 0.5],
    ],
    color: "#000",
    size: 4,
  };

  it("hits a point near the segment, in pixel space", () => {
    // Segment runs y=250 from x=20 to x=180.
    expect(strokeHitTest(horizontal, 100, 255, 4, pad)).toBe(true);
    expect(strokeHitTest(horizontal, 100, 270, 4, pad)).toBe(false);
    // Past the end cap.
    expect(strokeHitTest(horizontal, 195, 250, 4, pad)).toBe(false);
  });

  it("handles single-point strokes (dots)", () => {
    const dot: Stroke = { points: [[0.5, 0.5, 0.5]], color: "#000", size: 4 };
    expect(strokeHitTest(dot, 101, 251, 3, pad)).toBe(true);
    expect(strokeHitTest(dot, 120, 250, 3, pad)).toBe(false);
  });

  it("eraseAt removes only touched strokes and preserves identity when nothing is hit", () => {
    const other: Stroke = { ...horizontal, points: [[0.5, 0.1, 0.5], [0.5, 0.2, 0.5]] };
    const list = [horizontal, other];
    expect(eraseAt(list, 100, 250, 4, pad)).toEqual([other]);
    expect(eraseAt(list, 5, 495, 4, pad)).toBe(list);
  });
});

describe("outlineToSvgPath", () => {
  it("returns empty for degenerate outlines and a closed path otherwise", () => {
    expect(outlineToSvgPath([[0, 0]])).toBe("");
    const d = outlineToSvgPath([
      [0, 0],
      [10, 0],
      [10, 10],
      [0, 10],
    ]);
    expect(d.startsWith("M0.00,0.00")).toBe(true);
    expect(d.endsWith("Z")).toBe(true);
  });
});
