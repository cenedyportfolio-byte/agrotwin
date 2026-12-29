"use client";

import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { cn } from "cn";
import { FileUp, Loader2, PencilLine, RotateCcw, Save, Trash2, Undo2, ZoomIn, ZoomOut } from "lucide-react";
import { api } from "@/lib/api";
import type { Corner, TrainingLineOnMap, TrainingWhere } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { SELECT } from "./styles";

const ZOOMS = [1, 2, 4];
const STEP: Record<string, Corner> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
const AT_REST = 5; // px a pointer may move in a click

/** A line that is not saved yet. */
interface Draft {
  rings: Corner[][];
  /** Each click adds a corner; false: the line is closed, its corners are moved. */
  drawing: boolean;
}

/** The orthophoto with its field line: drawn here, read from a file, or taken from a field in AgroTwin. */
export function LineEditor(props: { where: TrainingWhere; id: string; busy: boolean; onChosen: () => void }) {
  const { where, id } = props;
  const line = useQuery({ queryKey: ["training-line", where, id], queryFn: () => api.getTrainingLine(where, id) });
  if (line.isError) return <p className="text-sm text-problem">{line.error.message}</p>;
  if (!line.data)
    return (
      <p className="text-sm text-muted-foreground">
        <Loader2 className="inline animate-spin" size={14} /> Loading…
      </p>
    );
  return <Editor {...props} onMap={line.data} />;
}

function Editor({
  where,
  id,
  busy,
  onChosen,
  onMap,
}: {
  where: TrainingWhere;
  id: string;
  busy: boolean;
  onChosen: () => void;
  onMap: TrainingLineOnMap;
}) {
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [picked, setPicked] = useState<number | null>(null); // the corner "Remove this corner" is about
  const [zoom, setZoom] = useState(1);
  const choose = useMutation({
    mutationFn: (how: () => Promise<void>) => how(),
    onSuccess: async () => {
      await Promise.all(
        ["training-line", "training-source", "training-estimate"].map((key) => qc.invalidateQueries({ queryKey: [key, where, id] })),
      );
      setDraft(null);
      setPicked(null);
      onChosen();
    },
  });

  const rings = draft?.rings ?? onMap.rings;
  const corners = rings[0] ?? [];
  const drawing = draft?.drawing ?? false;
  const locked = busy || choose.isPending;
  const change = (outer: Corner[], more: Partial<Draft> = {}) =>
    setDraft({ drawing, ...more, rings: [outer, ...rings.slice(1)] });
  const removeCorner = (i: number) => {
    change(corners.filter((_, at) => at !== i));
    setPicked(null);
  };
  const start = () => {
    choose.reset();
    setPicked(null);
    setDraft({ rings: [[]], drawing: true });
  };
  const { line, fields } = onMap;

  return (
    <div className="space-y-3 rounded-lg border border-border bg-surface-2 p-3 sm:p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" disabled={locked} onClick={start}>
          <PencilLine /> {corners.length ? "Draw a new line" : "Draw the line"}
        </Button>
        <Button size="sm" variant="outline" disabled={locked} onClick={() => input.current?.click()}>
          <FileUp /> From a file (KML, KMZ, GeoJSON)
        </Button>
        {fields.length > 0 && (
          <select
            aria-label="Take the line of a field"
            value=""
            disabled={locked}
            onChange={(e) => {
              const field_id = e.target.value;
              choose.mutate(() => api.setTrainingLine(where, id, { field_id }));
            }}
            className={cn(SELECT, "h-7 min-w-0 max-w-full bg-background py-0 text-[0.8rem]")}
          >
            <option value="">From a field in AgroTwin…</option>
            {fields.map((f) => (
              <option key={f.id} value={f.id}>
                {f.name}
              </option>
            ))}
          </select>
        )}
        {line?.chosen && (
          <Button
            size="sm"
            variant="outline"
            disabled={locked}
            onClick={() => choose.mutate(() => api.forgetTrainingLine(where, id))}
          >
            <RotateCcw /> Back to the automatic line
          </Button>
        )}
        <span className="ml-auto flex gap-1">
          <Button
            size="icon-sm"
            variant="outline"
            aria-label="Smaller"
            disabled={zoom === ZOOMS[0]}
            onClick={() => setZoom(ZOOMS[ZOOMS.indexOf(zoom) - 1])}
          >
            <ZoomOut />
          </Button>
          <Button
            size="icon-sm"
            variant="outline"
            aria-label="Larger"
            disabled={zoom === ZOOMS.at(-1)}
            onClick={() => setZoom(ZOOMS[ZOOMS.indexOf(zoom) + 1])}
          >
            <ZoomIn />
          </Button>
        </span>
      </div>
      <input
        ref={input}
        type="file"
        accept=".kml,.kmz,.geojson,.json"
        aria-label="File with the field line"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = ""; // the same file can be chosen again after a fix
          if (file) choose.mutate(() => api.setTrainingLineFile(where, id, file));
        }}
      />

      <Canvas
        picture={api.trainingLinePictureUrl(where, id)}
        onMap={onMap}
        rings={rings}
        drawing={drawing}
        locked={locked}
        zoom={zoom}
        picked={picked}
        onPick={setPicked}
        onChange={change}
        onRemove={removeCorner}
      />

      <div className="flex flex-wrap items-center gap-2">
        {draft && (
          <>
            <Button
              size="sm"
              disabled={locked || corners.length < 3}
              onClick={() => choose.mutate(() => api.setTrainingLine(where, id, { rings }))}
            >
              {choose.isPending ? <Loader2 className="animate-spin" /> : <Save />} Save the line
            </Button>
            {drawing && (
              <Button size="sm" variant="outline" disabled={locked || !corners.length} onClick={() => removeCorner(corners.length - 1)}>
                <Undo2 /> Undo the last corner
              </Button>
            )}
          </>
        )}
        {!drawing && picked !== null && corners.length > 3 && (
          <Button size="sm" variant="outline" disabled={locked} onClick={() => removeCorner(picked)}>
            <Trash2 /> Remove this corner
          </Button>
        )}
        {draft && (
          <Button
            size="sm"
            variant="ghost"
            disabled={locked}
            onClick={() => {
              setDraft(null);
              setPicked(null);
              choose.reset();
            }}
          >
            Cancel
          </Button>
        )}
        <p className="min-w-0 flex-1 basis-60 text-xs text-muted-foreground">
          {busy
            ? "Something is running for this orthophoto. The line can be changed when that is done."
            : drawing
              ? "Click the corners of the field one after the other. At the end, click the first corner again or save."
              : corners.length
                ? "Drag a corner to move it, or a small dot between two corners to add one."
                : "Draw the line around the part of the map to cut, or take it from a file."}
        </p>
      </div>
      {choose.isError && <p className="text-sm text-problem">{choose.error.message}</p>}
      <p className="text-xs text-muted-foreground">
        This line is only for the images here. The field&apos;s own outline, its acres and its crop health stay as they are.
      </p>
    </div>
  );
}

/** The picture of the map with the line on it. */
function Canvas({
  picture,
  onMap,
  rings,
  drawing,
  locked,
  zoom,
  picked,
  onPick,
  onChange,
  onRemove,
}: {
  picture: string;
  onMap: TrainingLineOnMap;
  rings: Corner[][];
  drawing: boolean;
  locked: boolean;
  zoom: number;
  picked: number | null;
  onPick: (corner: number | null) => void;
  onChange: (outer: Corner[], more?: Partial<Draft>) => void;
  onRemove: (corner: number) => void;
}) {
  const area = useRef<HTMLDivElement>(null);
  /** What the pointer holds: a corner, or (-1) the map, where a click adds one. */
  const held = useRef<{ corner: number; x: number; y: number; moved: boolean } | null>(null);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  const corners = rings[0] ?? [];

  const place = (e: React.PointerEvent): Corner => {
    const box = area.current!.getBoundingClientRect();
    const inside = (v: number) => Math.min(1, Math.max(0, v));
    return [inside((e.clientX - box.left) / box.width), inside((e.clientY - box.top) / box.height)];
  };
  const hold = (e: React.PointerEvent, corner: number) => {
    if (locked || e.button !== 0) return;
    e.stopPropagation(); // the map would take it for itself
    held.current = { corner, x: e.clientX, y: e.clientY, moved: false };
    if (corner < 0) return;
    area.current!.setPointerCapture(e.pointerId); // the corner follows also when the pointer is faster
    onPick(corner);
  };
  const move = (e: React.PointerEvent) => {
    const now = held.current;
    if (!now) return;
    now.moved ||= Math.hypot(e.clientX - now.x, e.clientY - now.y) > AT_REST;
    if (now.moved && now.corner >= 0) onChange(corners.map((c, i) => (i === now.corner ? place(e) : c)));
  };
  const letGo = (e: React.PointerEvent) => {
    const now = held.current;
    held.current = null;
    if (!now || now.moved || !drawing) return;
    if (now.corner < 0) onChange([...corners, place(e)]);
    else if (now.corner === 0 && corners.length >= 3) {
      onPick(null);
      onChange(corners, { drawing: false });
    }
  };
  const onKey = (e: React.KeyboardEvent, i: number) => {
    const step = STEP[e.key];
    if (locked) return;
    if (step) {
      e.preventDefault(); // no scrolling
      const box = area.current!.getBoundingClientRect();
      onChange(corners.map(([x, y], at) => (at === i ? [x + step[0] / box.width, y + step[1] / box.height] : [x, y])));
    } else if ((e.key === "Delete" || e.key === "Backspace") && (drawing || corners.length > 3)) onRemove(i);
  };

  const shape = rings.map((ring) => (ring.length ? `M${ring.map((c) => c.join(" ")).join("L")}${ring.length > 2 ? "Z" : ""}` : "")).join("");
  const at = ([x, y]: Corner) => ({ left: `${x * 100}%`, top: `${y * 100}%` });
  if (failed) return <p className="text-sm text-problem">The picture of the map could not be loaded.</p>;
  return (
    <div className="max-h-[75vh] overflow-auto rounded-md border border-border bg-background">
      <div
        ref={area}
        onPointerDown={(e) => hold(e, -1)}
        onPointerMove={move}
        onPointerUp={letGo}
        onPointerCancel={() => (held.current = null)}
        className={cn("relative select-none overflow-hidden", drawing && !locked && "cursor-crosshair")}
        style={{ width: `${zoom * 100}%`, aspectRatio: `${onMap.width} / ${onMap.height}` }}
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- made by the backend, behind the sign-in */}
        <img
          src={picture}
          alt="The orthophoto"
          draggable={false}
          onLoad={() => setReady(true)}
          onError={() => setFailed(true)}
          className="absolute inset-0 size-full"
        />
        {!ready && (
          <p className="absolute inset-0 grid place-items-center text-sm text-muted-foreground">
            <span>
              <Loader2 className="inline animate-spin" size={14} /> Making a picture of the map…
            </span>
          </p>
        )}
        <svg viewBox="0 0 1 1" preserveAspectRatio="none" className="pointer-events-none absolute inset-0 size-full" aria-hidden>
          <path d={shape} fillRule="evenodd" className="fill-green-400/15 stroke-black/60" strokeWidth={5} vectorEffect="non-scaling-stroke" />
          <path d={shape} className="fill-none stroke-green-400" strokeWidth={2.5} vectorEffect="non-scaling-stroke" />
        </svg>
        {!drawing &&
          corners.map((c, i) => {
            const next = corners[(i + 1) % corners.length];
            const middle: Corner = [(c[0] + next[0]) / 2, (c[1] + next[1]) / 2];
            return (
              <span
                key={`between ${i}`}
                aria-hidden
                onPointerDown={(e) => {
                  if (locked || e.button !== 0) return;
                  onChange([...corners.slice(0, i + 1), middle, ...corners.slice(i + 1)]);
                  hold(e, i + 1);
                }}
                style={at(middle)}
                className="absolute size-2.5 -translate-1/2 cursor-copy touch-none rounded-full border border-black/50 bg-green-400/80"
              />
            );
          })}
        {corners.map((c, i) => (
          <button
            key={i}
            type="button"
            aria-label={`Corner ${i + 1}`}
            disabled={locked}
            onPointerDown={(e) => hold(e, i)}
            onKeyDown={(e) => onKey(e, i)}
            onFocus={() => onPick(i)}
            style={at(c)}
            className={cn(
              "absolute size-4 -translate-1/2 touch-none rounded-full border-2 border-black/60 bg-white outline-none focus-visible:ring-3 focus-visible:ring-green-400",
              picked === i && "bg-green-400",
              drawing && i === 0 && corners.length >= 3 ? "size-5 cursor-pointer" : "cursor-move",
            )}
          />
        ))}
      </div>
    </div>
  );
}
