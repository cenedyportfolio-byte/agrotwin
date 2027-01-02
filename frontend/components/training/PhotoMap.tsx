"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Maximize, Minus, Plus } from "lucide-react";
import { cn } from "cn";
import { api } from "@/lib/api";
import type { LabelledImage, LabelsOnMap, TrainingImagesId, TrainingMapLayer } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { many, shortName, STATES } from "./states";
import { startDrawing, useCanvasView, type View } from "./useCanvasView";

const TILE = 512; // pixels of a tile's side (backend training_map.TILE)
const KEPT = 500; // tiles in memory
const CLICK_PX = 4; // a mouse that moved less has clicked

/** Loads the tiles of maps, and says when another one has come. */
function useTiles(images: TrainingImagesId) {
  const kept = useRef(new Map<string, HTMLImageElement>());
  const [count, setCount] = useState(0);
  const base = `${images.where} ${images.source_id} ${images.group}`;
  useEffect(() => {
    const mine = kept.current;
    return () => {
      for (const tile of mine.values()) tile.src = "";
      mine.clear();
    };
  }, [base]);

  /** The tile, if it is there; `load`: fetch it if not. */
  function get(map: TrainingMapLayer, zoom: number, column: number, row: number, load: boolean): HTMLImageElement | null {
    const url = api.trainingMapTileUrl(images, map, zoom, column, row);
    const tiles = kept.current;
    let tile = tiles.get(url);
    if (!tile && load) {
      tile = new Image();
      tile.onload = () => setCount((n) => n + 1);
      tile.src = url;
      tiles.set(url, tile);
      if (tiles.size > KEPT) tiles.delete(tiles.keys().next().value as string);
    } else if (tile && load) {
      tiles.delete(url); // the one used last is the last to go
      tiles.set(url, tile);
    }
    return tile?.complete && tile.naturalWidth ? tile : null;
  }
  return { get, count };
}

type Tiles = ReturnType<typeof useTiles>;

function drawMap(ctx: CanvasRenderingContext2D, tiles: Tiles, map: TrainingMapLayer, view: View, box: { width: number; height: number }) {
  const coarsest = Math.max(0, Math.ceil(Math.log2(Math.max(map.left + map.width, map.top + map.height) / TILE)));
  const finest = Math.floor(-Math.log2(map.scale)); // its own pixels, or a little finer
  const sharp = Math.floor(-Math.log2(view.scale * (window.devicePixelRatio || 1)));
  const wanted = Math.min(Math.max(sharp, finest), coarsest);
  ctx.imageSmoothingEnabled = view.scale < map.scale * 2; // seen from close, its pixels are shown as they are
  // what is there of the coarser ones first: no hole while the sharp ones come
  for (let zoom = coarsest; zoom >= wanted; zoom--) {
    const side = TILE * 2 ** zoom;
    const range = (from: number, to: number, start: number, end: number): [number, number] => [
      Math.max(0, Math.floor(Math.max(from, start) / side)),
      Math.ceil(Math.min(to, end) / side) - 1,
    ];
    const [c0, c1] = range(view.x, view.x + box.width / view.scale, map.left, map.left + map.width);
    const [r0, r1] = range(view.y, view.y + box.height / view.scale, map.top, map.top + map.height);
    for (let row = r0; row <= r1; row++)
      for (let column = c0; column <= c1; column++) {
        const tile = tiles.get(map, zoom, column, row, zoom === wanted || zoom === coarsest);
        if (!tile) continue;
        // whole screen pixels, or thin lines show between the tiles
        const x = Math.round((column * side - view.x) * view.scale);
        const y = Math.round((row * side - view.y) * view.scale);
        const x2 = Math.round(((column + 1) * side - view.x) * view.scale);
        const y2 = Math.round(((row + 1) * side - view.y) * view.scale);
        ctx.drawImage(tile, x, y, x2 - x, y2 - y);
      }
  }
}

/** One or two maps of the same ground, side by side with a line between them
 * that can be moved, with the squares of the images and their labels on top. */
export function PhotoMap({
  images,
  map,
  compare = null,
  size,
  squares = [],
  labels = null,
  onOpen,
  className,
}: {
  images: TrainingImagesId;
  /** null: it is not there any more, only the squares are shown. */
  map: TrainingMapLayer | null;
  /** To the right of the line. */
  compare?: TrainingMapLayer | null;
  /** Of the images, in the map's pixels. */
  size: number;
  squares?: LabelledImage[];
  labels?: LabelsOnMap | null;
  /** An image's square was clicked. */
  onOpen?: (image: LabelledImage) => void;
  className?: string;
}) {
  // around all of the maps
  const shown = [map, compare].filter((m) => m !== null);
  const width = Math.max(1, ...(map ? shown.map((m) => m.left + m.width) : squares.map((s) => s.x + size)));
  const height = Math.max(1, ...(map ? shown.map((m) => m.top + m.height) : squares.map((s) => s.y + size)));
  const { holder, canvas, box, view, pinch, toPicture, pan, zoom, showAll } = useCanvasView(width, height, 16);
  const tiles = useTiles(images);
  const [split, setSplit] = useState(0.5);
  const [over, setOver] = useState<LabelledImage | null>(null);
  const press = useRef<{ x: number; y: number; moved: boolean } | null>(null);

  // one path for each class, made once: a map can have thousands of labels
  const paths = useMemo(() => {
    const out = new Map<string, { path: Path2D; color: string; ai: boolean }>();
    for (const [kind, ai, ...corners] of labels?.shapes ?? []) {
      const key = `${kind} ${ai}`;
      const found = out.get(key) ?? { path: new Path2D(), color: labels?.classes[kind]?.color ?? "#fff", ai: ai === 1 };
      out.set(key, found);
      found.path.moveTo(corners[0], corners[1]);
      for (let i = 2; i < corners.length; i += 2) found.path.lineTo(corners[i], corners[i + 1]);
      found.path.closePath();
    }
    return [...out.values()];
  }, [labels]);

  useEffect(() => {
    if (!canvas.current || !box || !view) return;
    const ctx = startDrawing(canvas.current, box);
    if (!ctx) return;
    const middle = compare ? box.width * split : box.width;
    for (const [layer, from, to] of [
      [map, 0, middle],
      [compare, middle, box.width],
    ] as const) {
      if (!layer || to <= from) continue;
      ctx.save();
      ctx.beginPath();
      ctx.rect(from, 0, to - from, box.height);
      ctx.clip();
      drawMap(ctx, tiles, layer, view, box);
      ctx.restore();
    }
    const side = size * view.scale;
    for (const image of squares) {
      const x = (image.x - view.x) * view.scale;
      const y = (image.y - view.y) * view.scale;
      if (x > box.width || y > box.height || x + side < 0 || y + side < 0) continue;
      const { color } = STATES[image.state];
      ctx.globalAlpha = image === over ? 0.45 : image.state === "open" ? 0 : 0.22;
      ctx.fillStyle = color;
      ctx.fillRect(x, y, side, side);
      ctx.globalAlpha = 0.9;
      ctx.strokeStyle = image === over ? "#fff" : color;
      ctx.lineWidth = image === over ? 2 : 1;
      ctx.strokeRect(x + 0.5, y + 0.5, side - 1, side - 1);
    }
    ctx.globalAlpha = 1;
    ctx.save();
    ctx.scale(view.scale, view.scale);
    ctx.translate(-view.x, -view.y);
    for (const { path, color, ai } of paths) {
      ctx.setLineDash(ai ? [5 / view.scale, 3 / view.scale] : []);
      ctx.lineWidth = 3.5 / view.scale;
      ctx.strokeStyle = "rgba(0,0,0,0.55)";
      ctx.stroke(path);
      ctx.lineWidth = 1.8 / view.scale;
      ctx.strokeStyle = color;
      ctx.stroke(path);
    }
    ctx.restore();
  }, [canvas, box, view, tiles, map, compare, split, size, squares, over, paths]);

  const at = (e: React.PointerEvent) => {
    const [x, y] = toPicture(e);
    return squares.find((s) => x >= s.x && y >= s.y && x < s.x + size && y < s.y + size) ?? null;
  };
  return (
    <div
      className={cn("relative overflow-hidden rounded-xl border border-border bg-[#101510]", className)}
      style={{ touchAction: "none" }}
    >
      <div
        ref={holder}
        className={cn("absolute inset-0", over && onOpen ? "cursor-pointer" : "cursor-grab active:cursor-grabbing")}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          press.current = pinch.down(e) ? null : { x: e.clientX, y: e.clientY, moved: false };
        }}
        onPointerMove={(e) => {
          if (pinch.move(e)) return;
          const from = press.current;
          if (!from) {
            if (onOpen && e.pointerType === "mouse") setOver(at(e));
            return;
          }
          const [dx, dy] = [e.clientX - from.x, e.clientY - from.y];
          if (!from.moved && Math.hypot(dx, dy) < CLICK_PX) return;
          press.current = { x: e.clientX, y: e.clientY, moved: true };
          pan(dx, dy);
        }}
        onPointerUp={(e) => {
          const clicked = !pinch.up(e) && press.current && !press.current.moved;
          press.current = null;
          const image = clicked && onOpen ? at(e) : null;
          if (image) onOpen?.(image);
        }}
        onPointerCancel={(e) => {
          pinch.up(e);
          press.current = null;
        }}
        onPointerLeave={() => setOver(null)}
      >
        <canvas ref={canvas} className="size-full" aria-label="Map" />
      </div>
      {compare && box && <Divider split={split} onMove={setSplit} holder={holder} />}
      {over && onOpen && (
        <p className="pointer-events-none absolute bottom-2 left-2 rounded bg-black/70 px-2 py-1 text-xs text-white">
          {shortName(over.name)} · {STATES[over.state].label}
          {over.shapes > 0 && ` · ${many(over.shapes, "label")}`}
        </p>
      )}
      <ZoomButtons zoom={zoom} showAll={showAll} className="absolute right-2 bottom-2" />
    </div>
  );
}

/** The line between two maps. */
function Divider({
  split,
  onMove,
  holder,
}: {
  split: number;
  onMove: (split: number) => void;
  holder: React.RefObject<HTMLDivElement | null>;
}) {
  const move = (x: number) => {
    const at = holder.current?.getBoundingClientRect();
    if (at) onMove(Math.min(Math.max((x - at.left) / at.width, 0.02), 0.98));
  };
  return (
    <div
      role="slider"
      tabIndex={0}
      aria-label="Line between the two maps"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(split * 100)}
      onKeyDown={(e) => {
        const by = { ArrowLeft: -0.02, ArrowRight: 0.02 }[e.key];
        if (by) onMove(Math.min(Math.max(split + by, 0.02), 0.98));
      }}
      onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)}
      onPointerMove={(e) => e.currentTarget.hasPointerCapture(e.pointerId) && move(e.clientX)}
      className="absolute inset-y-0 w-8 -translate-x-1/2 cursor-ew-resize outline-none"
      style={{ left: `${split * 100}%`, touchAction: "none" }}
    >
      <span className="absolute inset-y-0 left-1/2 w-0.5 -translate-x-1/2 bg-white shadow-[0_0_4px_rgba(0,0,0,0.8)]" />
      <span className="absolute top-1/2 left-1/2 flex size-8 -translate-1/2 items-center justify-center rounded-full bg-white text-sm font-bold text-black shadow">
        ⇔
      </span>
    </div>
  );
}

export function ZoomButtons({ zoom, showAll, className }: { zoom: (factor: number) => void; showAll: () => void; className?: string }) {
  return (
    <div className={cn("flex flex-col gap-1", className)}>
      <Button variant="secondary" size="icon" aria-label="Zoom in" onClick={() => zoom(1.6)}>
        <Plus />
      </Button>
      <Button variant="secondary" size="icon" aria-label="Zoom out" onClick={() => zoom(1 / 1.6)}>
        <Minus />
      </Button>
      <Button variant="secondary" size="icon" aria-label="Show all of it" title="Show all of it" onClick={showAll}>
        <Maximize />
      </Button>
    </div>
  );
}
