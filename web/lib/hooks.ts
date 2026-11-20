"use client";

import { useEffect, useState, type RefObject } from "react";

/** Width of an element, tracked with ResizeObserver (0 until measured). */
export function useElementWidth(ref: RefObject<HTMLElement | null>): number {
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width ?? 0;
      setWidth((prev) => (Math.abs(prev - w) < 0.5 ? prev : w));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  return width;
}

/**
 * Whether an element is within `margin` of the scroll viewport. Used to
 * mount heavy content (canvases) only for pages near the screen.
 */
export function useNearViewport(
  ref: RefObject<HTMLElement | null>,
  root: RefObject<HTMLElement | null>,
  margin = "1200px 0px",
): boolean {
  const [near, setNear] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const io = new IntersectionObserver(
      (entries) => {
        const entry = entries[entries.length - 1];
        if (entry) setNear(entry.isIntersecting);
      },
      { root: root.current, rootMargin: margin },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [ref, root, margin]);
  return near;
}

/** `value`, updated only after it has stopped changing for `ms`. */
export function useDebouncedValue<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(value), ms);
    return () => window.clearTimeout(t);
  }, [value, ms]);
  return debounced;
}
