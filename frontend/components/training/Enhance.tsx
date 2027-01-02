"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileArchive, Loader2, Map as MapIcon, Shuffle, Sparkles, SquarePen, Trash2 } from "lucide-react";
import { cn } from "cn";
import { api } from "@/lib/api";
import { fileSize } from "@/lib/bytes";
import { serverTime } from "@/lib/serverTime";
import { isMeasured, layerName, layerNames, wayName } from "@/lib/trainingLayers";
import type { EnhanceMethod, TrainingProject, TrainingSet, TrainingShown } from "@/lib/types";
import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { JobPanel, useTrainingJob } from "./JobPanel";
import { NeedsModel, useModelFiles } from "./ModelFiles";
import { shortName } from "./states";
import { SELECT } from "./styles";
import { imagesHref, useImagesChanged } from "./useImages";

const PART_PX = 128; // the side of the part that is compared, in the image's pixels
const WAYS: { method: EnhanceMethod; about: string }[] = [
  { method: "localsr", about: "Clearer, and close to the original. Recommended." },
  { method: "realesrgan", about: "Sharper, but paints details that are not in the photo. Slow. Only for photos." },
  { method: "bicubic", about: "No AI: larger, but not clearer." },
];
/** About how many bytes an enhanced image and its part of the map take, for each of its pixels. */
const PHOTO_BYTES = { 2: 1.1, 4: 0.7 };
const GREY_BYTES = { 2: 0.65, 4: 0.4 };
/** The same for a TIFF with the measured values: a band of a drone's camera, and an index. */
const valueBytes = (layer: string) => (["GREEN", "RED", "RED_EDGE", "NIR"].includes(layer) ? 1.8 : 2.9);

/** Makes the cut images larger and clearer, and puts them together to one map of each kind (backend training_enhance). */
export function Enhance({ images }: { images: TrainingProject }) {
  const qc = useQueryClient();
  const kinds = images.shown.filter((s) => s.scale === 1);
  const photos = kinds.filter((s) => !isMeasured(s.layer));
  const [scale, setScale] = useState<2 | 4>(2);
  const [method, setMethod] = useState<EnhanceMethod>("localsr");
  const [layers, setLayers] = useState(() => (photos.length ? photos : kinds).map((s) => s.layer));
  const [values, setValues] = useState(false);
  const key = ["training-images-job", "enhance", images.where, images.source_id, images.group];
  const source = useQuery({
    queryKey: ["training-source", images.where, images.source_id],
    queryFn: () => api.getTrainingSource(images.where, images.source_id),
  });
  const refresh = useImagesChanged();
  const { job, busy } = useTrainingJob(key, () => api.getImagesJob(images, "enhance"), refresh);
  const start = useMutation({
    mutationFn: () => api.enhanceImages(images, { layers, method, scale, values }),
    onSuccess: (queued) => qc.setQueryData(key, queued),
  });
  const { ready } = useModelFiles();
  const sets = source.data?.sets.filter((s) => s.group === images.group) ?? [];
  const made = sets.filter((s) => s.enhanced);
  const isThere = (layer: string, tif: boolean) =>
    made.some(
      (s) => s.options.layer === layer && s.enhanced?.method === method && s.enhanced.scale === scale && (s.options.format === "tif") === tif,
    );
  /** Measurements that were cut as TIFF, too. */
  const hasValues = (layer: string) =>
    isMeasured(layer) && sets.some((s) => !s.enhanced && s.options.layer === layer && s.options.format === "tif");

  const pixels = images.images * (images.size * scale) ** 2;
  const bytes = layers.reduce(
    (sum, layer) =>
      sum +
      (isThere(layer, false) ? 0 : pixels * (isMeasured(layer) ? GREY_BYTES : PHOTO_BYTES)[scale]) +
      (values && hasValues(layer) && !isThere(layer, true) ? pixels * valueBytes(layer) : 0),
    0,
  );
  const unfit = method === "realesrgan" && layers.some(isMeasured);
  const usable = method === "bicubic" || ready(method);
  const tick = (layer: string, on: boolean) =>
    setLayers(kinds.map((s) => s.layer).filter((l) => (l === layer ? on : layers.includes(l))));

  if (!kinds.length)
    return <p className="text-sm text-muted-foreground">The images these were enhanced from are deleted. Cut the orthophoto again first.</p>;
  return (
    <div className="max-w-5xl space-y-5">
      <p className="text-sm text-muted-foreground">
        Makes the cut images larger and clearer, then puts them together to one map. The orthophoto and the images you have stay
        as they are. Labels fit the enhanced images too.
      </p>
      <section className="space-y-4 rounded-xl border border-border bg-surface p-4 sm:p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-sm font-semibold">1. Compare on one image first</h2>
          <div role="group" aria-label="How much larger" className="flex rounded-lg border border-border bg-surface-2 p-0.5 text-sm">
            {([2, 4] as const).map((s) => (
              <button
                key={s}
                type="button"
                aria-pressed={scale === s}
                onClick={() => setScale(s)}
                className={cn("rounded-md px-3 py-1", scale === s ? "bg-brand text-primary-foreground" : "text-muted-foreground")}
              >
                {s}× larger
              </button>
            ))}
          </div>
        </div>
        <Compare images={images} kinds={kinds} scale={scale} />
      </section>
      <section className="space-y-4 rounded-xl border border-border bg-surface p-4 sm:p-5">
        <h2 className="text-sm font-semibold">2. Enhance all {images.images.toLocaleString()} images</h2>
        {kinds.length > 1 && (
          <fieldset className="space-y-2 text-sm">
            <legend className="mb-1.5">Of these maps</legend>
            <div className="flex flex-wrap gap-x-5 gap-y-2">
              {kinds.map(({ layer }) => (
                <label key={layer} className="flex cursor-pointer items-center gap-2">
                  <Checkbox checked={layers.includes(layer)} onCheckedChange={(on) => tick(layer, on === true)} /> {layerName(layer)}
                </label>
              ))}
              {(layers.length < kinds.length || photos.length > 0) && (
                <Button
                  variant="outline"
                  size="xs"
                  onClick={() => setLayers((layers.length < kinds.length ? kinds : photos).map((s) => s.layer))}
                >
                  {layers.length < kinds.length ? "All of them" : "Only the photos"}
                </Button>
              )}
            </div>
          </fieldset>
        )}
        {layers.some(isMeasured) && (
          <p className="text-xs text-muted-foreground">
            Bands and indices are measurements. Each measured value is kept: the small pixels that are made of one pixel have
            exactly its value as their average. The AI only decides how it is spread over them.
          </p>
        )}
        {layers.some(hasValues) && (
          <label className="flex cursor-pointer items-start gap-2 text-sm">
            <Checkbox className="mt-0.5" checked={values} onCheckedChange={(on) => setValues(on === true)} />
            <span>
              Also as TIFF with the values, for calculations{" "}
              <span className="text-muted-foreground">(for looking and labelling, the JPG images are enough)</span>
            </span>
          </label>
        )}
        <div className="grid gap-2 sm:grid-cols-3">
          {WAYS.map((way) => (
            <label
              key={way.method}
              className={cn(
                "flex cursor-pointer gap-2 rounded-lg border p-3 text-sm",
                method === way.method ? "border-brand bg-brand/5" : "border-border",
              )}
            >
              <input
                type="radio"
                name="method"
                checked={method === way.method}
                onChange={() => setMethod(way.method)}
                className="mt-0.5 accent-brand"
              />
              <span>
                <span className="font-medium">{wayName(way.method)}</span>
                <span className="block text-xs text-muted-foreground">{way.about}</span>
              </span>
            </label>
          ))}
        </div>
        {method !== "bicubic" && <NeedsModel id={method}>This way needs an AI model that is not on this computer yet.</NeedsModel>}
        <div className="flex flex-wrap items-center gap-3">
          <Button size="lg" disabled={busy || start.isPending || !usable || unfit || !bytes} onClick={() => start.mutate()}>
            {busy || start.isPending ? <Loader2 className="animate-spin" /> : <Sparkles />} Enhance all images {scale}×
          </Button>
          <p className="min-w-0 flex-1 basis-64 text-sm text-muted-foreground">
            {!layers.length
              ? "Tick at least one map."
              : unfit
                ? `${wayName(method)} is only for photos. Choose LocalSR, or untick ${layerNames(layers.filter(isMeasured))}.`
                : !bytes
                  ? "These are there already, see below."
                  : `Makes images of ${images.size * scale} × ${images.size * scale} pixels${
                      layers.length > 1 ? `, and one map of each of the ${layers.length} kinds` : " and one map of them"
                    }, in new folders: about ${fileSize(bytes)}.`}
          </p>
        </div>
        {start.error && <p className="text-sm text-problem">{start.error.message}</p>}
      </section>
      <JobPanel job={job} title="Enhancing the images" />
      <section className="space-y-3">
        <h2 className="text-sm font-semibold">3. Enhanced images</h2>
        {source.isError && <p className="text-sm text-problem">{source.error.message}</p>}
        {source.data && made.length === 0 && (
          <p className="text-sm text-muted-foreground">None yet. They show up here, with their map.</p>
        )}
        {WAYS.flatMap((way) => [2, 4].map((times) => made.filter((s) => s.enhanced?.method === way.method && s.enhanced.scale === times)))
          .filter((same) => same.length > 0)
          .map((same) => (
            <EnhancedSets key={`${same[0].enhanced?.method} ${same[0].enhanced?.scale}`} images={images} sets={same} onChanged={refresh} />
          ))}
      </section>
    </div>
  );
}

/** One image: click on a place, and see that part of it in every way. */
function Compare({ images, kinds, scale }: { images: TrainingProject; kinds: TrainingShown[]; scale: number }) {
  const overview = useQuery({
    queryKey: ["training-labels", images.where, images.source_id, images.group],
    queryFn: () => api.getLabelsOverview(images),
  });
  const all = overview.data?.images ?? [];
  const [at, setAt] = useState<number | null>(null);
  const [asked, setAsked] = useState<string | null>(null);
  const kind = kinds.find((s) => s.layer === asked) ?? kinds[0];
  const image = all[at ?? Math.floor(all.length / 2)]; // the first ones lie at the edge of the field
  const size = Math.min(PART_PX, images.size);
  const middle = (images.size - size) / 2;
  const [place, setPlace] = useState({ x: middle, y: middle });
  if (overview.isError) return <p className="text-sm text-problem">{overview.error.message}</p>;
  if (!image) return <Loader2 className="animate-spin text-muted-foreground" size={18} />;
  const url = api.shownImageUrl(images, kind, image.name);
  const share = (v: number) => `${(v / images.size) * 100}%`;
  const ways = (["bicubic", "localsr", "realesrgan"] as const).filter((way) => way !== "realesrgan" || !isMeasured(kind.layer));
  return (
    <div className="grid gap-4 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
      <div className="space-y-2">
        <button
          type="button"
          aria-label="Choose the part to compare"
          className="relative block w-full cursor-crosshair overflow-hidden rounded-lg border border-border"
          onClick={(e) => {
            const box = e.currentTarget.getBoundingClientRect();
            const put = (v: number) => Math.round(Math.min(Math.max(v * images.size - size / 2, 0), images.size - size));
            if (e.detail) setPlace({ x: put((e.clientX - box.left) / box.width), y: put((e.clientY - box.top) / box.height) });
          }}
        >
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={url} alt={shortName(image.name)} className="block aspect-square w-full" />
          <span
            className="absolute border-2 border-yellow-300 shadow-[0_0_0_1px_rgba(0,0,0,0.7)]"
            style={{ left: share(place.x), top: share(place.y), width: share(size), height: share(size) }}
          />
        </button>
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
          <span>{shortName(image.name)} · click on a place to compare it</span>
          <span className="flex items-center gap-2">
            {kinds.length > 1 && (
              <select aria-label="Map" value={kind.layer} onChange={(e) => setAsked(e.target.value)} className={cn(SELECT, "py-1 text-xs")}>
                {kinds.map((s) => (
                  <option key={s.layer} value={s.layer}>
                    {layerName(s.layer)}
                  </option>
                ))}
              </select>
            )}
            <Button variant="outline" size="xs" onClick={() => setAt(Math.floor(Math.random() * all.length))}>
              <Shuffle /> Another image
            </Button>
          </span>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-2 self-start">
        <Panel title="As it is">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={url}
            alt="As it is"
            className="absolute max-w-none"
            style={{
              width: `${(images.size / size) * 100}%`,
              left: `${(-place.x / size) * 100}%`,
              top: `${(-place.y / size) * 100}%`,
              imageRendering: "pixelated",
            }}
          />
        </Panel>
        {ways.map((method) => (
          <Way key={method} images={images} part={{ layer: kind.layer, name: image.name, method, scale, ...place, size }} />
        ))}
      </div>
    </div>
  );
}

function Way({ images, part }: { images: TrainingProject; part: Parameters<typeof api.compareWays>[1] }) {
  const { find, ready } = useModelFiles();
  const model = part.method === "bicubic" ? null : find(part.method);
  const usable = part.method === "bicubic" || ready(part.method);
  const made = useQuery({
    queryKey: ["training-compare", images.where, images.source_id, images.group, part],
    queryFn: () => api.compareWays(images, part),
    enabled: usable,
    staleTime: Infinity,
    gcTime: 60_000,
    retry: false,
  });
  return (
    <Panel title={wayName(part.method)}>
      {!usable && model ? (
        <div className="absolute inset-0 flex items-center justify-center p-2 text-center">
          <NeedsModel id={model.id} className="border-0 bg-transparent p-0 text-xs [&_button]:h-auto [&_button]:py-1 [&_button]:whitespace-normal">
            Not on this computer yet.
          </NeedsModel>
        </div>
      ) : made.data ? (
        /* eslint-disable-next-line @next/next/no-img-element */
        <img src={made.data} alt={wayName(part.method)} className="absolute inset-0 size-full" />
      ) : (
        <div className="absolute inset-0 flex items-center justify-center p-3 text-center text-xs text-muted-foreground">
          {made.error ? made.error.message : <Loader2 className="animate-spin" size={18} />}
        </div>
      )}
    </Panel>
  );
}

function Panel({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <figure className="relative aspect-square overflow-hidden rounded-lg border border-border bg-surface-2">
      {children}
      <figcaption className="absolute top-1 left-1 rounded bg-black/65 px-1.5 py-0.5 text-[11px] text-white">{title}</figcaption>
    </figure>
  );
}

/** What one way of enhancing made: a line for each map. */
function EnhancedSets({ images, sets, onChanged }: { images: TrainingProject; sets: TrainingSet[]; onChanged: () => void }) {
  const remove = useMutation({
    mutationFn: async (gone: TrainingSet[]) => {
      for (const set of gone) await api.deleteTrainingSet(images.where, images.source_id, set.name);
    },
    onSettled: onChanged,
  });
  const [first] = sets;
  const size = first.options.tile_px * (first.enhanced?.scale ?? 1); // tile_px: of the images they were made from
  const link = cn(buttonVariants({ variant: "outline", size: "xs" }));
  const drop = (gone: TrainingSet[], what: string) =>
    window.confirm(`Delete ${what}? Your labels and the other images stay.`) && remove.mutate(gone);
  return (
    <div className="space-y-3 rounded-xl border border-border bg-surface p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="font-medium">
            {wayName(first.enhanced?.method ?? null)} {first.enhanced?.scale}×{" "}
            <span className="font-normal text-muted-foreground">
              · {first.images.toLocaleString()} images of {size} × {size} pixels
              {sets.length > 1 && " in each folder"}
            </span>
          </h3>
          <p className="text-[11px] break-all text-muted-foreground">
            Folder: {sets.length > 1 ? first.folder.replace(/[\\/][^\\/]*$/, "") : first.folder}
          </p>
        </div>
        <Link href={imagesHref("/training/annotate", images)} className={cn(buttonVariants({ variant: "outline", size: "sm" }))}>
          <SquarePen /> Annotate
        </Link>
      </div>
      <ul className="text-sm">
        {sets.map((set) => {
          const name = `${layerName(set.options.layer)}${set.options.format === "tif" ? " with its values (TIFF)" : ""}`;
          return (
            <li key={set.name} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-t border-border py-2 last:pb-0">
              <span className="min-w-0 flex-1 basis-60">
                <span className="font-medium">{name}</span>
                <span className="block text-xs text-muted-foreground">
                  {serverTime(set.made_at)?.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })} · images{" "}
                  {fileSize(set.size_bytes)}
                  {set.stitched &&
                    ` · map ${fileSize(set.stitched.size_bytes)}, ${set.stitched.width.toLocaleString()} × ${set.stitched.height.toLocaleString()} pixels`}
                </span>
              </span>
              <span className="flex flex-wrap gap-1.5">
                {set.stitched && (
                  <Link href={imagesHref("/training/map", images, { map: set.name })} className={cn(buttonVariants({ size: "xs" }))}>
                    <MapIcon /> See it on the map
                  </Link>
                )}
                <a href={api.trainingZipUrl(images.where, images.source_id, set.name)} download className={link}>
                  <FileArchive /> ZIP of the images
                </a>
                <Button
                  variant="outline"
                  size="xs"
                  disabled={remove.isPending}
                  onClick={() => drop([set], `the enhanced ${name} images${set.stitched ? " and their map" : ""}`)}
                >
                  {remove.isPending && remove.variables.includes(set) ? <Loader2 className="animate-spin" /> : <Trash2 />} Delete
                </Button>
              </span>
            </li>
          );
        })}
      </ul>
      {sets.length > 1 && (
        <Button variant="outline" size="xs" disabled={remove.isPending} onClick={() => drop(sets, `all ${sets.length} folders of this list`)}>
          <Trash2 /> Delete all {sets.length}
        </Button>
      )}
      {remove.error && <p className="text-sm text-problem">{remove.error.message}</p>}
    </div>
  );
}
