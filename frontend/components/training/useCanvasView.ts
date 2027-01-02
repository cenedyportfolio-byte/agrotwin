"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/** What a canvas shows of a picture: the picture's point in its top left
 * corner, and how many screen pixels one of the picture's takes. */
export interface View {
  x: number;
  y: number;
  scale: number;
}

interface Box {
  width: number;
  height: number;
}

const WHEEL = 0.0016; // how fast the wheel zooms
const MARGIN = 12; // screen pixels around a picture that is shown whole

function whole(width: number, height: number, box: Box): View {
  const scale = Math.min((box.width - 2 * MARGIN) / width, (box.height - 2 * MARGIN) / height);
  return { scale, x: (width - box.width / scale) / 2, y: (height - box.height / scale) / 2 };
}

/** Panning and zooming a picture of `width` x `height` pixels drawn on a canvas:
 * the wheel, two fingers, buttons. What a mouse button or one finger does is up
 * to the component. Until somebody zooms, the whole picture is shown. */
export function useCanvasView(width: number, height: number, closest = 24) {
  const holder = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [box, setBox] = useState<Box | null>(null);
  const [moved, setMoved] = useState<View | null>(null);
  const view = moved ?? (box && whole(width, height, box));
  const latest = useRef<{ view: View | null; box: Box | null }>({ view: null, box: null });
  useEffect(() => {
    latest.current = { view, box };
  });

  useEffect(() => {
    const element = holder.current;
    if (!element) return;
    const watch = new ResizeObserver(([entry]) => {
      const { width: w, height: h } = entry.contentRect;
      if (w > 0 && h > 0) setBox({ width: w, height: h });
    });
    watch.observe(element);
    return () => watch.disconnect();
  }, []);

  /** Zooms so that the picture's point under (x, y) of the canvas stays there. */
  const zoomAt = useCallback(
    (factor: number, x: number, y: number, dx = 0, dy = 0) => {
      const { view: now, box: size } = latest.current;
      if (!now || !size) return;
      const smallest = whole(width, height, size).scale * 0.5;
      const scale = Math.min(Math.max(now.scale * factor, smallest), Math.max(closest, smallest));
      const next = { scale, x: now.x + x / now.scale - (x + dx) / scale, y: now.y + y / now.scale - (y + dy) / scale };
      // some of the picture always stays in sight
      next.x = Math.min(Math.max(next.x, -0.9 * (size.width / scale)), width - 0.1 * (size.width / scale));
      next.y = Math.min(Math.max(next.y, -0.9 * (size.height / scale)), height - 0.1 * (size.height / scale));
      latest.current.view = next; // several events can come before the next render
      setMoved(next);
    },
    [width, height, closest],
  );

  useEffect(() => {
    const element = holder.current;
    if (!element) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const at = element.getBoundingClientRect();
      const step = e.deltaMode === 1 ? e.deltaY * 30 : e.deltaY;
      zoomAt(Math.exp(-step * WHEEL * (e.ctrlKey ? 4 : 1)), e.clientX - at.left, e.clientY - at.top);
    };
    element.addEventListener("wheel", onWheel, { passive: false }); // React's own can't stop the page from scrolling
    return () => element.removeEventListener("wheel", onWheel);
  }, [zoomAt]);

  const fingers = useRef(new Map<number, { x: number; y: number }>());
  /** For the pointer handlers: true while two fingers move the picture. */
  const pinch = {
    down(e: React.PointerEvent): boolean {
      if (e.pointerType === "touch") fingers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
      return fingers.current.size > 1;
    },
    move(e: React.PointerEvent): boolean {
      const before = fingers.current.get(e.pointerId);
      if (!before) return false;
      const other = [...fingers.current].find(([id]) => id !== e.pointerId)?.[1];
      fingers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (!other || !holder.current) return false;
      const at = holder.current.getBoundingClientRect();
      const factor =
        Math.hypot(e.clientX - other.x, e.clientY - other.y) / Math.max(1, Math.hypot(before.x - other.x, before.y - other.y));
      const middle = { x: (before.x + other.x) / 2 - at.left, y: (before.y + other.y) / 2 - at.top };
      zoomAt(factor, middle.x, middle.y, (e.clientX - before.x) / 2, (e.clientY - before.y) / 2);
      return true;
    },
    up(e: React.PointerEvent): boolean {
      const two = fingers.current.size > 1;
      fingers.current.delete(e.pointerId);
      return two;
    },
  };

  /** The picture's point at a place of the window. */
  const toPicture = (e: { clientX: number; clientY: number }): [number, number] => {
    const at = holder.current?.getBoundingClientRect();
    const now = latest.current.view;
    if (!at || !now) return [0, 0];
    return [now.x + (e.clientX - at.left) / now.scale, now.y + (e.clientY - at.top) / now.scale];
  };

  return {
    holder,
    canvas,
    box,
    view,
    pinch,
    toPicture,
    pan: (dx: number, dy: number) => zoomAt(1, 0, 0, dx, dy),
    zoom: (factor: number) => box && zoomAt(factor, box.width / 2, box.height / 2),
    showAll: () => setMoved(null),
    /** Shows this part of the picture. */
    show: (next: View) => setMoved(next),
  };
}

/** The canvas in the screen's own pixels, empty, with CSS pixels as its unit. */
export function startDrawing(canvas: HTMLCanvasElement, box: Box): CanvasRenderingContext2D | null {
  const dpr = window.devicePixelRatio || 1;
  const [w, h] = [Math.round(box.width * dpr), Math.round(box.height * dpr)];
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  const context = canvas.getContext("2d");
  context?.setTransform(dpr, 0, 0, dpr, 0, 0);
  context?.clearRect(0, 0, box.width, box.height);
  return context;
}
