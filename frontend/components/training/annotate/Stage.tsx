"use client";

import { useEffect, useRef, useState } from "react";
import { cn } from "cn";
import type { LabelClass } from "@/lib/types";
import { ZoomButtons } from "../PhotoMap";
import { startDrawing, useCanvasView } from "../useCanvasView";
import { area, boxCorners, boxOf, contains, distance, nearestCorner, nearestSide, simplify, type Point } from "./geometry";
import { corners, type Action, type Shape } from "./shapes";

export type Tool = "select" | "ai" | "polygon" | "free" | "box" | "hand";

/** What somebody asked the AI to outline: places on the plant (1) and beside it (0), or a box around it. */
export interface Ask {
  points: [number, number, 0 | 1][];
  box: [number, number, number, number] | null;
}

const CLICK_PX = 5; // less than that is a click, not a drag
const FREE_STEP_PX = 3; // of the screen, between two corners drawn by hand
const SMALLEST = 3; // square pixels of a label

type Press =
  | { kind: "pan"; x: number; y: number }
  | { kind: "corner"; id: number; index: number; began: boolean }
  | { kind: "side"; id: number; after: number; from: Point }
  | { kind: "move"; id: number; from: Point; points: Point[]; began: boolean }
  | { kind: "point" }
  | { kind: "ai"; from: Point; to: Point; x: number; y: number; part: "new" | "more" | "less" }
  | { kind: "box"; from: Point; to: Point }
  | { kind: "free"; points: Point[] };

/** The image with its labels: draws them, and turns what the mouse, a pen or a
 * finger does into labels. Two fingers and the wheel zoom; the middle button,
 * the Ctrl key, and dragging beside a label, move the image. */
export function Stage({
  picture,
  size,
  shapes,
  selected,
  classes,
  checked,
  hidden,
  tool,
  part,
  ask,
  asking,
  outline,
  onOutline,
  act,
  onNew,
  onAsk,
}: {
  picture: HTMLImageElement | null;
  /** Of the image as it was cut, in which the corners are. */
  size: number;
  shapes: Shape[];
  selected: number | null;
  classes: LabelClass[];
  /** The image is done: what the AI drew counts as looked at. */
  checked: boolean;
  /** Without the labels. */
  hidden: boolean;
  tool: Tool;
  /** What a click of the AI tool does when no key is held: another plant, or a part of the last one. */
  part: "new" | "more" | "less";
  /** The places the last outline of the AI was made for. */
  ask: Ask | null;
  /** Places the AI is looking at now. */
  asking: Point[];
  /** The corners of the polygon that is being drawn. */
  outline: Point[];
  onOutline: (points: Point[]) => void;
  act: (action: Action) => void;
  onNew: (type: "polygon" | "rectangle", points: Point[]) => void;
  onAsk: (ask: Ask, part: "new" | "more" | "less") => void;
}) {
  const { holder, canvas, box, view, pinch, toPicture, pan, zoom, showAll } = useCanvasView(size, size, 40);
  const press = useRef<Press | null>(null);
  const [drag, setDrag] = useState<Press | null>(null); // a copy of it, to draw
  const [cursor, setCursor] = useState<Point | null>(null);
  const [over, setOver] = useState<number | null>(null);
  const color = (label: string) => classes.find((c) => c.name === label)?.color ?? "#ffffff";

  useEffect(() => {
    if (!canvas.current || !box || !view) return;
    const ctx = startDrawing(canvas.current, box);
    if (!ctx) return;
    const s = view.scale;
    const at = ([x, y]: Point): Point => [(x - view.x) * s, (y - view.y) * s];
    const trace = (points: Point[], close = true) => {
      ctx.beginPath();
      points.forEach((p, i) => (i ? ctx.lineTo(...at(p)) : ctx.moveTo(...at(p))));
      if (close) ctx.closePath();
    };
    /** A line that shows on light and on dark ground. */
    const line = (shade: string, width: number, dash: number[] = []) => {
      ctx.setLineDash(dash);
      ctx.lineWidth = width + 2;
      ctx.strokeStyle = "rgba(0,0,0,0.55)";
      ctx.stroke();
      ctx.lineWidth = width;
      ctx.strokeStyle = shade;
      ctx.stroke();
      ctx.setLineDash([]);
    };
    const dot = (p: Point, radius: number, fill: string) => {
      ctx.beginPath();
      ctx.arc(...at(p), radius, 0, 2 * Math.PI);
      ctx.fillStyle = fill;
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = "rgba(0,0,0,0.75)";
      ctx.stroke();
    };

    if (picture) {
      // from close, the image's own pixels are shown as they are
      ctx.imageSmoothingEnabled = s < (2 * picture.naturalWidth) / size;
      ctx.drawImage(picture, ...at([0, 0]), size * s, size * s);
    }
    if (!hidden) {
      for (const shape of shapes) {
        const chosen = shape.id === selected;
        trace(shape.points);
        ctx.fillStyle = color(shape.label);
        ctx.globalAlpha = chosen ? 0.3 : shape.id === over ? 0.25 : 0.12;
        ctx.fill();
        ctx.globalAlpha = 1;
        line(color(shape.label), chosen ? 2.5 : 1.5, shape.ai && !checked ? [7, 4] : []);
      }
      const named = shapes.find((x) => x.id === selected) ?? shapes.find((x) => x.id === over);
      if (named) {
        const [left, top] = at(boxOf(named.points).slice(0, 2) as Point);
        const text = named.label + (named.ai && !checked && named.score != null ? ` ${Math.round(named.score * 100)}%` : "");
        ctx.font = "600 12px system-ui, sans-serif";
        const width = ctx.measureText(text).width + 10;
        const y = Math.max(0, top - 21);
        ctx.fillStyle = "rgba(0,0,0,0.75)";
        ctx.fillRect(left, y, width, 18);
        ctx.fillStyle = color(named.label);
        ctx.fillText(text, left + 5, y + 13);
      }
      const chosen = shapes.find((x) => x.id === selected);
      if (chosen && tool === "select") for (const p of chosen.points) dot(p, chosen.points.length > 60 ? 3 : 4.5, "#ffffff");
    }
    if (tool === "polygon" && outline.length) {
      trace(cursor ? [...outline, cursor] : outline, false);
      line("#ffffff", 1.8);
      const closing = outline.length > 2 && cursor && distance(outline[0], cursor) * s < 12;
      outline.forEach((p, i) => dot(p, i === 0 && closing ? 8 : 4, i === 0 ? "#22c55e" : "#ffffff"));
    }
    if (drag?.kind === "free") {
      trace(drag.points, false);
      line("#ffffff", 1.8);
    }
    if (drag?.kind === "box" || (drag?.kind === "ai" && distance(drag.from, drag.to) * s > CLICK_PX)) {
      trace(boxCorners(drag.from, drag.to));
      line("#ffffff", 1.8, drag.kind === "ai" ? [6, 4] : []);
    }
    if (tool === "ai") for (const [x, y, on] of ask?.points ?? []) dot([x, y], 4.5, on ? "#22c55e" : "#ef4444");
    for (const p of asking) {
      ctx.beginPath();
      ctx.arc(...at(p), 11, 0, 2 * Math.PI);
      line("#ffffff", 2, [5, 4]);
    }
  });

  const reach = (e: React.PointerEvent) => (e.pointerType === "mouse" ? 8 : 16) / (view?.scale ?? 1);
  const inside = ([x, y]: Point): Point => [Math.min(Math.max(x, 0), size), Math.min(Math.max(y, 0), size)];
  /** The label at a place; of several the smallest. */
  const labelAt = (p: Point) =>
    hidden ? undefined : shapes.filter((x) => contains(x.points, p)).sort((a, b) => area(a.points) - area(b.points))[0];
  const closes = (p: Point, near: number) => outline.length > 2 && distance(outline[0], p) < near * 1.4;
  const set = (next: Press | null) => {
    press.current = next;
    setDrag(next);
  };

  function down(e: React.PointerEvent) {
    e.currentTarget.setPointerCapture(e.pointerId);
    if (pinch.down(e)) return set(null); // a second finger: it zooms, whatever the first one began
    const raw = toPicture(e);
    const p = inside(raw);
    const pans: Press = { kind: "pan", x: e.clientX, y: e.clientY };
    if (e.button === 1 || e.ctrlKey || tool === "hand") return set(pans);
    if (tool === "select") {
      const mine = hidden ? undefined : shapes.find((x) => x.id === selected);
      if (mine) {
        const index = nearestCorner(mine.points, raw, reach(e));
        if (index >= 0 && (e.button === 2 || e.altKey)) {
          if (mine.points.length > 3)
            act({ do: "change", id: mine.id, part: { points: mine.points.filter((_, i) => i !== index), type: "polygon", ai: false } });
          return;
        }
        if (index >= 0) return set({ kind: "corner", id: mine.id, index, began: false });
        const side = e.button === 0 ? nearestSide(mine.points, raw, reach(e)) : null;
        if (side) return set({ kind: "side", id: mine.id, after: side.after, from: p });
      }
      const hit = labelAt(raw);
      if (e.button !== 0) return;
      if (hit?.id !== selected) act({ do: "select", id: hit?.id ?? null });
      return set(hit ? { kind: "move", id: hit.id, from: p, points: hit.points, began: false } : pans);
    }
    if (tool === "ai") {
      const less = e.button === 2 || e.altKey || (part === "less" && !e.shiftKey);
      const how = !ask ? "new" : less ? "less" : e.shiftKey || part === "more" ? "more" : "new";
      return set({ kind: "ai", from: p, to: p, x: e.clientX, y: e.clientY, part: how });
    }
    if (e.button !== 0) return;
    if (tool === "polygon") return set({ kind: "point" });
    set(tool === "box" ? { kind: "box", from: p, to: p } : { kind: "free", points: [p] });
  }

  function move(e: React.PointerEvent) {
    if (pinch.move(e)) return;
    const raw = toPicture(e);
    const p = inside(raw);
    setCursor(p);
    const now = press.current;
    if (!now) {
      const id = tool === "select" && e.pointerType === "mouse" ? (labelAt(raw)?.id ?? null) : null;
      if (id !== over) setOver(id);
      return;
    }
    const shape = "id" in now ? shapes.find((x) => x.id === now.id) : undefined;
    switch (now.kind) {
      case "pan":
        pan(e.clientX - now.x, e.clientY - now.y);
        press.current = { ...now, x: e.clientX, y: e.clientY };
        break;
      case "corner": {
        if (!shape) break;
        const points =
          shape.type === "rectangle"
            ? boxCorners(shape.points[(now.index + 2) % 4], p)
            : shape.points.map((q, i) => (i === now.index ? p : q));
        // a box's corners are in a fixed order: the one that is held may be another one now
        const index = shape.type === "rectangle" ? Math.max(0, nearestCorner(points, p, Infinity)) : now.index;
        act({ do: "change", id: now.id, part: { points: corners(points, size), ai: false }, quiet: now.began });
        press.current = { ...now, index, began: true };
        break;
      }
      case "side": {
        if (!shape || distance(now.from, p) * (view?.scale ?? 1) < CLICK_PX) break;
        const points = [...shape.points.slice(0, now.after + 1), p, ...shape.points.slice(now.after + 1)];
        act({ do: "change", id: now.id, part: { points: corners(points, size), type: "polygon", ai: false } });
        press.current = { kind: "corner", id: now.id, index: now.after + 1, began: true };
        break;
      }
      case "move": {
        if (!now.began && distance(now.from, p) * (view?.scale ?? 1) < CLICK_PX) break;
        const [l, t, r, b] = boxOf(now.points);
        const dx = Math.min(Math.max(p[0] - now.from[0], -l), size - r);
        const dy = Math.min(Math.max(p[1] - now.from[1], -t), size - b);
        const points = corners(now.points.map(([x, y]) => [x + dx, y + dy]), size);
        act({ do: "change", id: now.id, part: { points, ai: false }, quiet: now.began });
        press.current = { ...now, began: true };
        break;
      }
      case "ai":
      case "box":
        set({ ...now, to: p });
        break;
      case "free":
        if (distance(now.points[now.points.length - 1], p) * (view?.scale ?? 1) >= FREE_STEP_PX)
          set({ kind: "free", points: [...now.points, p] });
        break;
    }
  }

  function up(e: React.PointerEvent) {
    const two = pinch.up(e);
    const now = press.current;
    set(null);
    if (two || !now) return;
    const p = inside(toPicture(e));
    const s = view?.scale ?? 1;
    if (now.kind === "point") {
      if (closes(p, reach(e))) finishOutline();
      else if (!outline.length || distance(outline[outline.length - 1], p) * s > 2) onOutline([...outline, p]);
    } else if (now.kind === "box") {
      const points = boxCorners(now.from, p);
      if (distance(now.from, p) * s > CLICK_PX && area(points) >= SMALLEST) onNew("rectangle", points);
    } else if (now.kind === "free") {
      const points = simplify([...now.points, p], 0.6 / Math.min(1, s));
      if (points.length > 2 && area(points) >= SMALLEST) onNew("polygon", points);
    } else if (now.kind === "ai") {
      const hit = now.part === "new" ? labelAt(now.from) : undefined;
      if (Math.hypot(e.clientX - now.x, e.clientY - now.y) > CLICK_PX) {
        const [a, , b] = boxCorners(now.from, p);
        onAsk({ points: [], box: [a[0], a[1], b[0], b[1]] }, "new");
      } else if (hit) act({ do: "select", id: hit.id }); // there is a label already
      else onAsk({ points: [[now.from[0], now.from[1], now.part === "less" ? 0 : 1]], box: null }, now.part);
    }
  }

  function finishOutline() {
    if (outline.length > 2 && area(outline) >= SMALLEST) onNew("polygon", outline);
    onOutline([]);
  }

  return (
    <div className="relative size-full overflow-hidden bg-[#101510]" style={{ touchAction: "none" }}>
      <div
        ref={holder}
        className={cn(
          "absolute inset-0",
          tool === "hand" ? "cursor-grab active:cursor-grabbing" : tool === "select" ? (over ? "cursor-pointer" : "") : "cursor-crosshair",
        )}
        onPointerDown={down}
        onPointerMove={move}
        onPointerUp={up}
        onPointerCancel={(e) => {
          pinch.up(e);
          set(null);
        }}
        onPointerLeave={() => {
          setCursor(null);
          setOver(null);
        }}
        onDoubleClick={() => tool === "polygon" && finishOutline()}
        onContextMenu={(e) => e.preventDefault()}
      >
        <canvas ref={canvas} className="size-full" aria-label="The image with its labels" />
      </div>
      <ZoomButtons zoom={zoom} showAll={showAll} className="absolute right-2 bottom-2" />
    </div>
  );
}
