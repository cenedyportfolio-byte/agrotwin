"use client";

import { useEffect, useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { cn } from "cn";
import { ChevronDown, Grid3x3, Loader2 } from "lucide-react";
import { api, isJobActive } from "@/lib/api";
import { layerName, layerNames } from "@/lib/trainingLayers";
import type { TrainingEstimate, TrainingMap, TrainingOptions, TrainingSource, TrainingWhere } from "@/lib/types";
import { ProcessingProgress } from "@/components/surveys/ProcessingProgress";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { FieldLine } from "./FieldLine";
import { TrainingSets } from "./TrainingSets";
import { SELECT } from "./styles";

const SIZES = [512, 640, 1024, 2048];
const SMALLEST = 256;
const LARGEST = 4096;
const KIND: Record<TrainingMap["kind"], string> = {
  detailed: "Detailed map",
  quick: "Quick map",
  imported: "Imported map",
  added: "Orthophoto",
};
const FORMAT_HINT: Record<TrainingOptions["format"], string> = {
  both: "Two folders of each map: JPG for labelling, TIFF with the GPS position.",
  jpg: "Small files. Right for most labelling tools and for YOLO.",
  png: "No loss of quality, but files several times larger.",
  tif: "Each image keeps its GPS position and all its bands. Opens in QGIS.",
};

/** What the form holds; the maps and the area are null until somebody chooses. */
interface Draft extends Omit<TrainingOptions, "kind" | "layer" | "also" | "area"> {
  family: string | null;
  /** Layers of the family that are not wanted. */
  without: string[];
  /** Layers left out because their images are there. Other squares: they are wanted again. */
  there: string[];
  area: TrainingOptions["area"] | null;
}

const FIRST: Draft = {
  family: null,
  without: [],
  there: [],
  area: null,
  tile_px: 1024, // the size AgroTwin's own detector looks at a map in
  overlap_percent: 0,
  format: "both",
  quality: 95,
  edges: "shift",
  max_empty_percent: 70,
};

/** Maps that are cut on the same squares: the RGB map, its bands and its indices. */
interface Family {
  key: string;
  /** The one whose pixels are used. */
  grid: TrainingMap;
  maps: TrainingMap[];
}

function families(maps: TrainingMap[]): Family[] {
  const found = new Map<string, Family>();
  for (const map of maps) {
    const key = `${map.kind} ${map.grid}`;
    const grid = maps.find((m) => m.kind === map.kind && m.layer === map.grid) ?? map;
    found.set(key, { key, grid, maps: [...(found.get(key)?.maps ?? []), map] });
  }
  return [...found.values()];
}

function familyName({ grid, maps }: Family): string {
  const more = maps.length > 1 ? ` and ${maps.length - 1} more` : "";
  return `${KIND[grid.kind]} · ${layerName(grid.layer)}${more}${grid.gsd_cm ? ` (${grid.gsd_cm.toFixed(2)} cm per pixel)` : ""}`;
}

function fileTypeHint(format: TrainingOptions["format"], maps: TrainingMap[]): string {
  if (format === "tif" || maps.every((m) => m.picture)) return FORMAT_HINT[format];
  return `${FORMAT_HINT[format]} As ${format === "png" ? "PNG" : "JPG"}, bands, indices and heights are grey pictures; only TIFF keeps their values.`;
}

function toOptions(draft: Draft, chosen: TrainingMap[], area: TrainingOptions["area"]): TrainingOptions | null {
  const [first, ...others] = chosen;
  if (!first) return null;
  return {
    kind: first.kind,
    layer: first.layer,
    also: others.map((m) => m.layer),
    area,
    tile_px: draft.tile_px,
    overlap_percent: draft.overlap_percent,
    format: draft.format,
    quality: draft.quality,
    edges: draft.edges,
    max_empty_percent: draft.max_empty_percent,
  };
}

/** The value once it has not changed for a moment. */
function useSettled<T>(value: T, ms = 400): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), ms);
    return () => window.clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

/** One flight or orthophoto: how to cut it, the job, and the sets of images made. */
export function TrainingImages({ where, id }: { where: TrainingWhere; id: string }) {
  const qc = useQueryClient();
  const source = useQuery({ queryKey: ["training-source", where, id], queryFn: () => api.getTrainingSource(where, id) });
  const { data: job } = useQuery({
    queryKey: ["training-job", where, id],
    queryFn: () => api.getTrainingJob(where, id),
    refetchInterval: (q) => (isJobActive(q.state.data) ? 1500 : false),
  });
  const busy = isJobActive(job);
  const cutting = job?.steps[0]?.key === "training_tiles"; // a flight's job can also be the making of its map
  // a job just finished: there may be a new set (the next one gets another name), or a new map
  useEffect(() => {
    if (busy) return;
    qc.invalidateQueries({ queryKey: ["training-source", where, id] });
    qc.invalidateQueries({ queryKey: ["training-estimate", where, id] });
  }, [busy, qc, where, id]);
  const make = useMutation({
    mutationFn: (options: TrainingOptions) => api.makeTrainingSet(where, id, options),
    onSuccess: (queued) => qc.setQueryData(["training-job", where, id], queued),
  });

  if (source.isError) return <p className="text-sm text-problem">{source.error.message}</p>;
  if (!source.data)
    return (
      <p className="text-sm text-muted-foreground">
        <Loader2 className="inline animate-spin" size={14} /> Loading…
      </p>
    );
  return (
    <>
      <CutForm
        where={where}
        id={id}
        source={source.data}
        busy={busy || make.isPending}
        note={busy && !cutting ? "This flight is being processed. Images can be made when that is done." : null}
        error={make.error?.message ?? null}
        onMake={(options) => make.mutate(options)}
      />
      {job && cutting && (busy || job.status === "FAILED") && (
        <ProcessingProgress job={job} title="Making the training images" />
      )}
      <TrainingSets where={where} id={id} sets={source.data.sets} />
    </>
  );
}

function CutForm({
  where,
  id,
  source,
  busy,
  note,
  error,
  onMake,
}: {
  where: TrainingWhere;
  id: string;
  source: TrainingSource;
  busy: boolean;
  note: string | null;
  error: string | null;
  onMake: (options: TrainingOptions) => void;
}) {
  const [draft, setDraft] = useState(FIRST);
  const [ownSize, setOwnSize] = useState(false);
  const edit = (part: Partial<Draft>) => setDraft((d) => ({ ...d, ...part }));
  /** For the settings that say which squares are cut. */
  const editSquares = (part: Partial<Draft>) => edit({ ...part, there: [] });
  const all = families(source.maps);
  const family = all.find((f) => f.key === draft.family) ?? all[0];
  const without = [...draft.without, ...draft.there];
  const chosen = family?.maps.filter((m) => !without.includes(m.layer)) ?? [];
  const area = source.line ? (draft.area ?? source.area) : "full";
  const options = toOptions(draft, chosen, area);
  const sizeOk = Number.isInteger(draft.tile_px) && draft.tile_px >= SMALLEST && draft.tile_px <= LARGEST;

  // as text: the same settings are the same value on every render
  const wanted = useSettled(options && sizeOk ? JSON.stringify(options) : null);
  const estimate = useQuery({
    queryKey: ["training-estimate", where, id, wanted],
    queryFn: () => api.estimateTraining(where, id, JSON.parse(wanted as string)),
    enabled: !!wanted && !busy,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
    retry: false,
  });

  if (!family)
    return <p className="text-sm text-problem">The orthophoto&apos;s file can&apos;t be read.</p>;
  const { grid } = family;
  const ground = grid.gsd_cm ? (grid.gsd_cm * draft.tile_px) / 100 : null;

  return (
    <section className="rounded-xl border border-border bg-surface p-4 sm:p-5 space-y-4">
      <h2 className="font-semibold text-sm">2. How to cut it</h2>
      <div className="grid gap-4 sm:grid-cols-2">
        {all.length > 1 && (
          <Field
            label="Map"
            hint={
              family.maps.length === 1 && all.some((f) => f.grid.kind === grid.kind && f.maps.length > 1)
                ? "Cut in its own pixels: its images do not match the RGB images."
                : null
            }
          >
            <select value={family.key} onChange={(e) => editSquares({ family: e.target.value })} className={cn(SELECT, "w-full")}>
              {all.map((f) => (
                <option key={f.key} value={f.key}>
                  {familyName(f)}
                </option>
              ))}
            </select>
          </Field>
        )}
        <Field label="Part of the map">
          <select
            value={area}
            onChange={(e) => editSquares({ area: e.target.value as TrainingOptions["area"] })}
            className={cn(SELECT, "w-full")}
          >
            <option value="field" disabled={!source.line}>
              Inside the green field line
            </option>
            <option value="full">The whole map</option>
          </select>
        </Field>
        {/* once somebody chose a line, it is the one to cut inside of */}
        <FieldLine where={where} id={id} source={source} area={area} busy={busy} onChosen={() => editSquares({ area: null })} />
        {family.maps.length > 1 && (
          <MapChoice family={family} without={without} onChange={(now) => edit({ without: now, there: [] })} />
        )}
        <Field
          label="Image size"
          hint={
            !sizeOk
              ? `From ${SMALLEST} to ${LARGEST} pixels.`
              : ground
                ? `Each image shows ${ground.toFixed(1)} × ${ground.toFixed(1)} m (${Math.round(ground / 0.3048)} × ${Math.round(ground / 0.3048)} ft) of the field.`
                : null
          }
          problem={!sizeOk}
        >
          <div className="flex gap-2">
            <select
              value={ownSize ? "own" : draft.tile_px}
              onChange={(e) => {
                setOwnSize(e.target.value === "own");
                if (e.target.value !== "own") editSquares({ tile_px: Number(e.target.value) });
              }}
              className={cn(SELECT, "min-w-0 flex-1")}
            >
              {SIZES.map((s) => (
                <option key={s} value={s}>
                  {s} × {s} pixels{s === FIRST.tile_px ? " (recommended)" : ""}
                </option>
              ))}
              <option value="own">Another size…</option>
            </select>
            {ownSize && (
              <Input
                type="number"
                aria-label="Size in pixels"
                min={SMALLEST}
                max={LARGEST}
                value={draft.tile_px || ""}
                aria-invalid={!sizeOk}
                onChange={(e) => editSquares({ tile_px: Number(e.target.value) })}
                className="h-auto w-24"
              />
            )}
          </div>
        </Field>
        <Field label="Overlap" hint="With overlap, a plant on the edge of one image is whole in the next, but is labelled twice.">
          <select
            value={draft.overlap_percent}
            onChange={(e) => editSquares({ overlap_percent: Number(e.target.value) })}
            className={cn(SELECT, "w-full")}
          >
            {[0, 10, 20, 25, 50].map((v) => (
              <option key={v} value={v}>
                {v === 0 ? "None" : `${v}%`}
              </option>
            ))}
          </select>
        </Field>
        <Field label="File type" hint={fileTypeHint(draft.format, chosen)}>
          <select
            value={draft.format}
            onChange={(e) => edit({ format: e.target.value as TrainingOptions["format"] })}
            className={cn(SELECT, "w-full")}
          >
            <option value="both">JPG and TIFF</option>
            <option value="jpg">Only JPG</option>
            <option value="png">Only PNG</option>
            <option value="tif">Only TIFF</option>
          </select>
        </Field>
      </div>

      <details className="group text-sm">
        <summary className="flex w-fit cursor-pointer list-none items-center gap-1 text-muted-foreground hover:text-foreground">
          <ChevronDown size={14} className="transition-transform group-open:rotate-180" /> More settings
        </summary>
        <div className="mt-3 grid gap-4 sm:grid-cols-2">
          <Field label="Along the right and bottom edge" hint="Every part of the map gets into an image either way.">
            <select
              value={draft.edges}
              onChange={(e) => editSquares({ edges: e.target.value as TrainingOptions["edges"] })}
              className={cn(SELECT, "w-full")}
            >
              <option value="shift">Move the last image inward (real pixels only)</option>
              <option value="mirror">Fill the last image with a mirror image</option>
            </select>
          </Field>
          <Field
            label={`Leave out images more than ${draft.max_empty_percent}% empty`}
            hint={`Empty: outside the photos or the field line. Dark soil and shadows do not count.${
              chosen.length > 1 ? " A square too empty in one map is left out of all." : ""
            }`}
          >
            <input
              type="range"
              min={0}
              max={100}
              step={5}
              value={draft.max_empty_percent}
              onChange={(e) => editSquares({ max_empty_percent: Number(e.target.value) })}
              className="block w-full accent-brand"
            />
          </Field>
          {(draft.format === "jpg" || draft.format === "both") && (
            <Field label={`JPG quality ${draft.quality}`} hint="95 is hard to tell from the original.">
              <input
                type="range"
                min={50}
                max={100}
                value={draft.quality}
                onChange={(e) => edit({ quality: Number(e.target.value) })}
                className="block w-full accent-brand"
              />
            </Field>
          )}
        </div>
      </details>

      <div className="flex flex-wrap items-center gap-3 border-t border-border pt-4">
        <Button
          size="lg"
          disabled={busy || !options || !sizeOk || (estimate.isError && !estimate.isFetching)}
          onClick={() => options && onMake(options)}
        >
          {busy && !note ? <Loader2 className="animate-spin" /> : <Grid3x3 />} Make the images
        </Button>
        <div className="min-w-0 flex-1 basis-60 text-sm" aria-live="polite">
          {note ? (
            <span className="text-muted-foreground">{note}</span>
          ) : !options ? (
            <span className="text-muted-foreground">Tick at least one map.</span>
          ) : estimate.isError && !estimate.isFetching ? (
            <span className="text-problem">{estimate.error.message}</span>
          ) : estimate.data ? (
            <div className={cn("space-y-1", estimate.isFetching && "opacity-50")}>
              <Expected estimate={estimate.data} />
              {!busy && (
                <CutAlready
                  names={estimate.data.already}
                  source={source}
                  chosen={chosen}
                  onLeaveOut={(layers) => edit({ there: layers })}
                />
              )}
            </div>
          ) : estimate.isFetching ? (
            <span className="text-muted-foreground">
              <Loader2 className="inline animate-spin" size={13} /> Counting the images… Big maps take a few seconds the
              first time.
            </span>
          ) : null}
        </div>
      </div>
      {error && <p className="text-sm text-problem">{error}</p>}
    </section>
  );
}

/** Which maps of the family to cut. */
function MapChoice({
  family,
  without,
  onChange,
}: {
  family: Family;
  without: string[];
  onChange: (without: string[]) => void;
}) {
  const { grid, maps } = family;
  const gsd = grid.gsd_cm;
  const coarser = gsd ? maps.filter((m) => !without.includes(m.layer) && m.gsd_cm && m.gsd_cm > gsd * 1.01) : [];
  return (
    <fieldset className="space-y-2 text-sm sm:col-span-2">
      <legend className="font-medium">Maps to cut</legend>
      <div className="flex flex-wrap gap-x-5 gap-y-2.5">
        {maps.map(({ layer }) => (
          <label key={layer} className="flex cursor-pointer items-center gap-2">
            <Checkbox
              checked={!without.includes(layer)}
              onCheckedChange={(on) => onChange(on ? without.filter((l) => l !== layer) : [...without, layer])}
            />
            {layerName(layer)}
          </label>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">
        All are cut on the same squares, under the same file names: a label drawn on one image fits that image in every
        map.
        {gsd && coarser.length > 0 && (
          <>
            {" "}
            {layerNames(coarser.map((m) => m.layer))} {coarser.length > 1 ? "are" : "is"} first enlarged to the pixels of the RGB
            map ({[...new Set(coarser.map((m) => m.gsd_cm?.toFixed(2)))].join(", ")} → {gsd.toFixed(2)} cm).
          </>
        )}
      </p>
    </fieldset>
  );
}

/** How many images there will be, and where. */
function Expected({ estimate }: { estimate: TrainingEstimate }) {
  const { images, folders, joins } = estimate;
  return (
    <>
      <p>
        {!joins && "About "}
        <span className="font-semibold">{images.toLocaleString()} images</span>
        {folders.length > 1 && ` in each of ${folders.length} folders`}{" "}
        <span className="text-muted-foreground">
          ({estimate.columns} × {estimate.rows} grid, {estimate.left_out.toLocaleString()} {joins ? "left out" : "too empty"})
        </span>
      </p>
      {joins && <p className="text-xs text-muted-foreground">The same images as in {joins}: labels made there fit.</p>}
      {folders.length <= 2 ? (
        <p className="break-all text-xs text-muted-foreground">
          {folders.length > 1 ? "Folders" : "Folder"}: {folders.join(" and ")}
        </p>
      ) : (
        <details className="text-xs text-muted-foreground">
          <summary className="w-fit cursor-pointer hover:text-foreground">Names of the folders</summary>
          <span className="break-all">{folders.join(", ")}</span>
        </details>
      )}
    </>
  );
}

/** Some of the maps were cut like this before: maybe there are labels on those images. */
function CutAlready({
  names,
  source,
  chosen,
  onLeaveOut,
}: {
  names: string[];
  source: TrainingSource;
  chosen: TrainingMap[];
  onLeaveOut: (layers: string[]) => void;
}) {
  const sets = source.sets.filter((s) => names.includes(s.name));
  if (!sets.length) return null;
  const layers = [...new Set(sets.map((s) => s.options.layer))];
  const where = [...new Set(sets.map((s) => s.group))].join(" and ");
  if (chosen.every((m) => layers.includes(m.layer)))
    return (
      <p className="text-xs text-muted-foreground">
        You have these images already: {where}, below. This makes them once more, under other names.
      </p>
    );
  return (
    <p className="text-xs text-muted-foreground">
      You have these images of {layerNames(layers)} already: {where}, below. If you labelled them,{" "}
      <button type="button" onClick={() => onLeaveOut(layers)} className="font-medium text-brand underline-offset-2 hover:underline">
        leave {layers.length > 1 ? "them" : layerNames(layers)} out
      </button>
      : the new images then get the same file names, and your labels fit them.
    </p>
  );
}

function Field({
  label,
  hint,
  problem,
  children,
}: {
  label: string;
  hint?: string | null;
  problem?: boolean;
  children: React.ReactNode;
}) {
  return (
    <label className="block space-y-1.5 text-sm">
      <span className="block font-medium">{label}</span>
      {children}
      {hint && <span className={cn("block text-xs", problem ? "text-problem" : "text-muted-foreground")}>{hint}</span>}
    </label>
  );
}
