/**
 * Pure stroke geometry: converting between pad pixels and the normalised
 * coordinates that are stored on the server, plus hit-testing for the eraser.
 *
 * Stored format (see `Stroke` in lib/api.ts):
 *   - x, y in 0..1 relative to the pad's width/height.
 *   - pressure in 0..1.
 *   - size in "reference pixels": CSS px when the pad is PAD_REFERENCE_WIDTH wide.
 *
 * Pads keep a fixed aspect ratio relative to their page, so a stroke drawn at
 * one zoom level redraws undistorted at any other.
 */
import type { Stroke, StrokePoint } from "./api";

export const PAD_REFERENCE_WIDTH = 400;

/** Decimal places kept when normalising, to keep payloads small. */
const COORD_DECIMALS = 4;
const PRESSURE_DECIMALS = 2;

export interface PadSize {
  width: number;
  height: number;
}

/** A point in pad pixel space: [x, y, pressure]. */
export type PixelPoint = [number, number, number];

function round(value: number, decimals: number): number {
  const f = 10 ** decimals;
  return Math.round(value * f) / f;
}

function clamp01(v: number): number {
  if (!Number.isFinite(v)) return 0;
  return v < 0 ? 0 : v > 1 ? 1 : v;
}

/** Pad pixels → stored 0..1 coordinates (clamped to the pad, rounded). */
export function normalisePoint(p: PixelPoint, pad: PadSize): StrokePoint {
  const w = pad.width || 1;
  const h = pad.height || 1;
  return [
    round(clamp01(p[0] / w), COORD_DECIMALS),
    round(clamp01(p[1] / h), COORD_DECIMALS),
    round(clamp01(p[2]), PRESSURE_DECIMALS),
  ];
}

/** Stored 0..1 coordinates → pad pixels. */
export function denormalisePoint(p: StrokePoint, pad: PadSize): PixelPoint {
  return [p[0] * pad.width, p[1] * pad.height, p[2]];
}

export function normalisePoints(points: PixelPoint[], pad: PadSize): StrokePoint[] {
  const out: StrokePoint[] = [];
  for (const p of points) {
    const n = normalisePoint(p, pad);
    const prev = out[out.length - 1];
    // Drop exact duplicates created by rounding to keep payloads lean.
    if (prev && prev[0] === n[0] && prev[1] === n[1] && prev[2] === n[2]) continue;
    out.push(n);
  }
  return out;
}

export function denormalisePoints(points: StrokePoint[], pad: PadSize): PixelPoint[] {
  return points.map((p) => denormalisePoint(p, pad));
}

/** Brush size in pad pixels for a stored (reference-pixel) size. */
export function sizeToPixels(size: number, padWidth: number): number {
  return (size * padWidth) / PAD_REFERENCE_WIDTH;
}

/**
 * Whether a stroke carries real pen pressure. Mouse input reports a constant
 * pressure (0.5 while pressed, or 0 on some devices), so if every point has
 * the same pressure we let perfect-freehand simulate it from velocity.
 */
export function hasRealPressure(points: StrokePoint[]): boolean {
  if (points.length < 2) return false;
  const first = points[0][2];
  return points.some((p) => p[2] !== first);
}

/**
 * Pressure to record for a pointer event. Mouse and pressure-less touch
 * report 0 or a fixed 0.5; we store 0.5 so the stroke reads as "no pressure".
 */
export function pressureFromPointer(pointerType: string, pressure: number): number {
  if (pointerType === "pen" && pressure > 0) return clamp01(pressure);
  return 0.5;
}

function distanceToSegmentSq(
  px: number,
  py: number,
  ax: number,
  ay: number,
  bx: number,
  by: number,
): number {
  const dx = bx - ax;
  const dy = by - ay;
  const lenSq = dx * dx + dy * dy;
  let t = lenSq === 0 ? 0 : ((px - ax) * dx + (py - ay) * dy) / lenSq;
  t = Math.max(0, Math.min(1, t));
  const cx = ax + t * dx;
  const cy = ay + t * dy;
  return (px - cx) ** 2 + (py - cy) ** 2;
}

/**
 * Does the eraser at pad-pixel position (x, y) with the given radius touch
 * the stroke? Hit-testing happens in pixel space so it is isotropic.
 */
export function strokeHitTest(
  stroke: Stroke,
  x: number,
  y: number,
  radius: number,
  pad: PadSize,
): boolean {
  const pts = stroke.points;
  if (pts.length === 0) return false;
  const reach = radius + sizeToPixels(stroke.size, pad.width) / 2;
  const reachSq = reach * reach;
  if (pts.length === 1) {
    const [ax, ay] = denormalisePoint(pts[0], pad);
    return (x - ax) ** 2 + (y - ay) ** 2 <= reachSq;
  }
  for (let i = 1; i < pts.length; i++) {
    const [ax, ay] = denormalisePoint(pts[i - 1], pad);
    const [bx, by] = denormalisePoint(pts[i], pad);
    if (distanceToSegmentSq(x, y, ax, ay, bx, by) <= reachSq) return true;
  }
  return false;
}

/** Remove every stroke the eraser touches. Returns the same array if none hit. */
export function eraseAt(
  strokes: Stroke[],
  x: number,
  y: number,
  radius: number,
  pad: PadSize,
): Stroke[] {
  const kept = strokes.filter((s) => !strokeHitTest(s, x, y, radius, pad));
  return kept.length === strokes.length ? strokes : kept;
}

/** Convert a perfect-freehand outline polygon into an SVG path string. */
export function outlineToSvgPath(outline: number[][]): string {
  const len = outline.length;
  if (len < 4) return "";
  const avg = (a: number, b: number) => (a + b) / 2;
  let a = outline[0];
  let b = outline[1];
  const c = outline[2];
  let d = `M${a[0].toFixed(2)},${a[1].toFixed(2)} Q${b[0].toFixed(2)},${b[1].toFixed(
    2,
  )} ${avg(b[0], c[0]).toFixed(2)},${avg(b[1], c[1]).toFixed(2)} T`;
  for (let i = 2; i < len - 1; i++) {
    a = outline[i];
    b = outline[i + 1];
    d += `${avg(a[0], b[0]).toFixed(2)},${avg(a[1], b[1]).toFixed(2)} `;
  }
  return d + "Z";
}
