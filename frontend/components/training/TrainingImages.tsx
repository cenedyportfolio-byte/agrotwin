"use client";

import { useEffect, useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { cn } from "cn";
import { ChevronDown, Grid3x3, Loader2 } from "lucide-react";
import { api, isJobActive } from "@/lib/api";
import type { TrainingMap, TrainingOptions, TrainingSource, TrainingWhere } from "@/lib/types";
import { ProcessingProgress } from "@/components/surveys/ProcessingProgress";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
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
  both: "Two folders with the same pieces: JPG for labelling, TIFF with the GPS position.",
  jpg: "Small files. Right for most labelling tools and for YOLO.",
  png: "No loss of quality, but files several times larger.",
  tif: "Each image keeps its GPS position and all its bands. Opens in QGIS.",
};

/** What the form holds; the map and the area are null until somebody chooses. */
interface Draft extends Omit<TrainingOptions, "kind" | "layer" | "area"> {
  map: string | null;
  area: TrainingOptions["area"] | null;
}

const FIRST: Draft = {
  map: null,
  area: null,
  tile_px: 1024, // the size AgroTwin's own detector looks at a map in
  overlap_percent: 0,
  format: "both",
  quality: 95,
  edges: "shift",
  max_empty_percent: 70,
};

function mapKey(m: TrainingMap): string {
  return `${m.kind} ${m.layer}`;
}

function toOptions(draft: Draft, source: TrainingSource): { map: TrainingMap; options: TrainingOptions } | null {
  const map = source.maps.find((m) => mapKey(m) === draft.map) ?? source.maps[0];
  if (!map) return null;
  return {
    map,
    options: {
      kind: map.kind,
      layer: map.layer,
      area: source.has_outline ? (draft.area ?? "field") : "full",
      tile_px: draft.tile_px,
      overlap_percent: draft.overlap_percent,
      format: map.picture ? draft.format : "tif",
      quality: draft.quality,
      edges: draft.edges,
      max_empty_percent: draft.max_empty_percent,
    },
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
  const made = toOptions(draft, source);
  const sizeOk = Number.isInteger(draft.tile_px) && draft.tile_px >= SMALLEST && draft.tile_px <= LARGEST;

  // as text: the same settings are the same value on every render
  const wanted = useSettled(made && sizeOk ? JSON.stringify(made.options) : null);
  const estimate = useQuery({
    queryKey: ["training-estimate", where, id, wanted],
    queryFn: () => api.estimateTraining(where, id, JSON.parse(wanted as string)),
    enabled: !!wanted && !busy,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
    retry: false,
  });

  if (!made)
    return <p className="text-sm text-problem">The orthophoto&apos;s file can&apos;t be read.</p>;
  const { map, options } = made;
  const ground = map.gsd_cm ? (map.gsd_cm * draft.tile_px) / 100 : null;

  return (
    <section className="rounded-xl border border-border bg-surface p-4 sm:p-5 space-y-4">
      <h2 className="font-semibold text-sm">2. How to cut it</h2>
      <div className="grid gap-4 sm:grid-cols-2">
        {source.maps.length > 1 && (
          <Field label="Map">
            <select value={mapKey(map)} onChange={(e) => edit({ map: e.target.value })} className={cn(SELECT, "w-full")}>
              {source.maps.map((m) => (
                <option key={mapKey(m)} value={mapKey(m)}>
                  {KIND[m.kind]} · {m.layer.replaceAll("_", " ")}
                  {m.gsd_cm ? ` (${m.gsd_cm.toFixed(2)} cm per pixel)` : ""}
                </option>
              ))}
            </select>
          </Field>
        )}
        {source.has_outline && (
          <Field label="Part of the map">
            <select
              value={options.area}
              onChange={(e) => edit({ area: e.target.value as TrainingOptions["area"] })}
              className={cn(SELECT, "w-full")}
            >
              <option value="field">Inside the green field line</option>
              <option value="full">The whole map</option>
            </select>
          </Field>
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
                if (e.target.value !== "own") edit({ tile_px: Number(e.target.value) });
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
                onChange={(e) => edit({ tile_px: Number(e.target.value) })}
                className="h-auto w-24"
              />
            )}
          </div>
        </Field>
        <Field label="Overlap" hint="With overlap, a plant on the edge of one image is whole in the next, but is labelled twice.">
          <select
            value={draft.overlap_percent}
            onChange={(e) => edit({ overlap_percent: Number(e.target.value) })}
            className={cn(SELECT, "w-full")}
          >
            {[0, 10, 20, 25, 50].map((v) => (
              <option key={v} value={v}>
                {v === 0 ? "None" : `${v}%`}
              </option>
            ))}
          </select>
        </Field>
        <Field label="File type" hint={map.picture ? FORMAT_HINT[options.format] : "This map holds measured values, which only TIFF can keep."}>
          <select
            value={options.format}
            disabled={!map.picture}
            onChange={(e) => edit({ format: e.target.value as TrainingOptions["format"] })}
            className={cn(SELECT, "w-full")}
          >
            <option value="both">JPG and TIFF (two folders)</option>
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
              onChange={(e) => edit({ edges: e.target.value as TrainingOptions["edges"] })}
              className={cn(SELECT, "w-full")}
            >
              <option value="shift">Move the last image inward (real pixels only)</option>
              <option value="mirror">Fill the last image with a mirror image</option>
            </select>
          </Field>
          <Field label={`Leave out images more than ${draft.max_empty_percent}% empty`} hint="Empty: outside the photos or the field line. Dark soil and shadows do not count.">
            <input
              type="range"
              min={0}
              max={100}
              step={5}
              value={draft.max_empty_percent}
              onChange={(e) => edit({ max_empty_percent: Number(e.target.value) })}
              className="block w-full accent-brand"
            />
          </Field>
          {(options.format === "jpg" || options.format === "both") && (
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
        <Button size="lg" disabled={busy || !sizeOk || (estimate.isError && !estimate.isFetching)} onClick={() => onMake(options)}>
          {busy && !note ? <Loader2 className="animate-spin" /> : <Grid3x3 />} Make the images
        </Button>
        <p className="min-w-0 flex-1 basis-60 text-sm" aria-live="polite">
          {note ? (
            <span className="text-muted-foreground">{note}</span>
          ) : estimate.isError && !estimate.isFetching ? (
            <span className="text-problem">{estimate.error.message}</span>
          ) : estimate.data ? (
            <span className={cn(estimate.isFetching && "opacity-50")}>
              About <span className="font-semibold">{estimate.data.images.toLocaleString()} images</span>
              {estimate.data.folders.length > 1 && ", each as JPG and TIFF"}
              <span className="text-muted-foreground">
                {" "}
                ({estimate.data.columns} × {estimate.data.rows} grid, {estimate.data.left_out.toLocaleString()} too empty)
              </span>
              <span className="block break-all text-xs text-muted-foreground">
                {estimate.data.folders.length > 1 ? "Folders" : "Folder"}: {estimate.data.folders.join(" and ")}
              </span>
            </span>
          ) : estimate.isFetching ? (
            <span className="text-muted-foreground">
              <Loader2 className="inline animate-spin" size={13} /> Counting the images… A big map takes a few seconds the
              first time.
            </span>
          ) : null}
        </p>
      </div>
      {error && <p className="text-sm text-problem">{error}</p>}
    </section>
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
