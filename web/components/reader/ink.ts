import { getStroke } from "perfect-freehand";
import type { Stroke } from "@/lib/api";
import type { EffectiveTheme } from "@/lib/theme";
import {
  denormalisePoints,
  hasRealPressure,
  outlineToSvgPath,
  sizeToPixels,
  type PadSize,
  type PixelPoint,
} from "@/lib/strokes";

export type InkTool = "pen" | "eraser";

export interface InkSettings {
  tool: InkTool;
  color: string;
  size: number;
}

/**
 * Stored colours are the light-theme values; in dark mode known colours are
 * shown as their lighter counterpart so dark ink stays visible.
 */
export const INK_COLORS = [
  { name: "Graphite", light: "#1f2937", dark: "#e5e7eb" },
  { name: "Blue", light: "#2563eb", dark: "#7fa8ff" },
  { name: "Red", light: "#c62828", dark: "#ff8a80" },
  { name: "Green", light: "#2e7d32", dark: "#7fd48a" },
] as const;

/** Sizes in reference pixels (see PAD_REFERENCE_WIDTH). */
export const INK_SIZES = [
  { name: "Fine", value: 3 },
  { name: "Medium", value: 6 },
  { name: "Bold", value: 10 },
] as const;

export const DEFAULT_INK: InkSettings = {
  tool: "pen",
  color: INK_COLORS[0].light,
  size: INK_SIZES[0].value,
};

export function displayColor(stored: string, theme: EffectiveTheme): string {
  if (theme === "light") return stored;
  const match = INK_COLORS.find((c) => c.light.toLowerCase() === stored.toLowerCase());
  return match ? match.dark : stored;
}

const FREEHAND = { thinning: 0.55, smoothing: 0.5, streamline: 0.45 } as const;

export function strokePath(
  points: PixelPoint[],
  sizePx: number,
  simulatePressure: boolean,
  last: boolean,
): Path2D | null {
  if (points.length === 0) return null;
  const outline = getStroke(points, { size: sizePx, ...FREEHAND, simulatePressure, last });
  const d = outlineToSvgPath(outline);
  return d ? new Path2D(d) : null;
}

export function drawStroke(
  ctx: CanvasRenderingContext2D,
  stroke: Stroke,
  pad: PadSize,
  theme: EffectiveTheme,
): void {
  const path = strokePath(
    denormalisePoints(stroke.points, pad),
    sizeToPixels(stroke.size, pad.width),
    !hasRealPressure(stroke.points),
    true,
  );
  if (!path) return;
  ctx.fillStyle = displayColor(stroke.color, theme);
  ctx.fill(path);
}
