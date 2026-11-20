"use client";

import { useEffect, useRef, type PointerEvent as ReactPointerEvent } from "react";
import type { Stroke } from "@/lib/api";
import type { EffectiveTheme } from "@/lib/theme";
import {
  eraseAt,
  normalisePoints,
  pressureFromPointer,
  sizeToPixels,
  type PixelPoint,
} from "@/lib/strokes";
import { displayColor, drawStroke, strokePath, type InkSettings } from "./ink";

const ERASER_RADIUS = 8;

interface Props {
  width: number;
  height: number;
  strokes: Stroke[];
  settings: InkSettings;
  /** When false the canvas only displays ink and ignores pointer input. */
  interactive: boolean;
  theme: EffectiveTheme;
  label: string;
  /** Called once per gesture with the new stroke list and the list before it. */
  onCommit: (next: Stroke[], previous: Stroke[]) => void;
}

function setupCanvas(canvas: HTMLCanvasElement, width: number, height: number) {
  const dpr = Math.min(window.devicePixelRatio || 1, 3);
  const w = Math.max(1, Math.round(width * dpr));
  const h = Math.max(1, Math.round(height * dpr));
  if (canvas.width !== w) canvas.width = w;
  if (canvas.height !== h) canvas.height = h;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  return ctx;
}

export function InkCanvas({
  width,
  height,
  strokes,
  settings,
  interactive,
  theme,
  label,
  onCommit,
}: Props) {
  const baseRef = useRef<HTMLCanvasElement>(null);
  const liveRef = useRef<HTMLCanvasElement>(null);
  const gesture = useRef<{
    pointerId: number;
    points: PixelPoint[];
    before: Stroke[];
    working: Stroke[];
  } | null>(null);
  const frame = useRef<number | null>(null);
  /** Once a pen has been used, ignore touch so a resting palm doesn't draw. */
  const penSeen = useRef(false);

  // Committed strokes (or the in-progress erase result) on the base layer.
  const paintBase = (list: Stroke[]) => {
    const canvas = baseRef.current;
    if (!canvas) return;
    const ctx = setupCanvas(canvas, width, height);
    if (!ctx) return;
    const pad = { width, height };
    for (const s of list) drawStroke(ctx, s, pad, theme);
  };

  useEffect(() => {
    paintBase(strokes);
    // paintBase is recreated each render; these are its real inputs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [strokes, width, height, theme]);

  useEffect(
    () => () => {
      if (frame.current !== null) cancelAnimationFrame(frame.current);
    },
    [],
  );

  const paintLive = () => {
    frame.current = null;
    const canvas = liveRef.current;
    const g = gesture.current;
    if (!canvas) return;
    const ctx = setupCanvas(canvas, width, height);
    if (!ctx || !g || settings.tool !== "pen") return;
    const path = strokePath(
      g.points,
      sizeToPixels(settings.size, width),
      !penSeen.current,
      false,
    );
    if (path) {
      ctx.fillStyle = displayColor(settings.color, theme);
      ctx.fill(path);
    }
  };

  const requestPaint = () => {
    if (frame.current === null) frame.current = requestAnimationFrame(paintLive);
  };

  const localPoint = (e: PointerEvent | ReactPointerEvent): PixelPoint => {
    const rect = liveRef.current!.getBoundingClientRect();
    return [e.clientX - rect.left, e.clientY - rect.top, pressureFromPointer(e.pointerType, e.pressure)];
  };

  const onPointerDown = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    if (!interactive || gesture.current) return;
    if (e.pointerType === "pen") penSeen.current = true;
    if (e.pointerType === "touch" && penSeen.current) return;
    if (e.pointerType === "mouse" && e.button !== 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    const p = localPoint(e);
    gesture.current = { pointerId: e.pointerId, points: [p], before: strokes, working: strokes };
    if (settings.tool === "eraser") erase(p);
    else requestPaint();
  };

  const erase = (p: PixelPoint) => {
    const g = gesture.current;
    if (!g) return;
    const next = eraseAt(g.working, p[0], p[1], ERASER_RADIUS, { width, height });
    if (next !== g.working) {
      g.working = next;
      paintBase(next);
    }
  };

  const onPointerMove = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    const g = gesture.current;
    if (!g || e.pointerId !== g.pointerId) return;
    const native = e.nativeEvent;
    const events =
      typeof native.getCoalescedEvents === "function" ? native.getCoalescedEvents() : [];
    const list = events.length ? events : [native];
    for (const ev of list) {
      const p = localPoint(ev);
      if (settings.tool === "eraser") erase(p);
      else g.points.push(p);
    }
    if (settings.tool === "pen") requestPaint();
  };

  const finish = (e: ReactPointerEvent<HTMLCanvasElement>, cancelled: boolean) => {
    const g = gesture.current;
    if (!g || e.pointerId !== g.pointerId) return;
    gesture.current = null;
    if (frame.current !== null) {
      cancelAnimationFrame(frame.current);
      frame.current = null;
    }
    const live = liveRef.current;
    if (live) setupCanvas(live, width, height);

    if (settings.tool === "eraser") {
      if (g.working !== g.before) onCommit(g.working, g.before);
      return;
    }
    if (cancelled) return;
    const points = normalisePoints(g.points, { width, height });
    if (points.length === 0) return;
    const stroke: Stroke = { points, color: settings.color, size: settings.size };
    onCommit([...g.before, stroke], g.before);
  };

  const cursor = !interactive ? "" : settings.tool === "eraser" ? "cursor-cell" : "cursor-crosshair";

  return (
    <div className="pointer-events-none absolute inset-0" style={{ width, height }}>
      <canvas
        ref={baseRef}
        role="img"
        aria-label={`${label}: ${strokes.length} ink ${strokes.length === 1 ? "stroke" : "strokes"}`}
        className="pointer-events-none absolute inset-0"
        style={{ width, height }}
      />
      <canvas
        ref={liveRef}
        aria-hidden
        className={`absolute inset-0 ${interactive ? `pointer-events-auto touch-none ${cursor}` : ""}`}
        style={{ width, height }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={(e) => finish(e, false)}
        onPointerCancel={(e) => finish(e, true)}
        onLostPointerCapture={(e) => finish(e, false)}
      />
    </div>
  );
}
