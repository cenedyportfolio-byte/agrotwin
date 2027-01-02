"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileArchive, Loader2, Map as MapIcon, Shuffle, Sparkles, SquarePen, Trash2 } from "lucide-react";
import { cn } from "cn";
import { api } from "@/lib/api";
import { fileSize } from "@/lib/bytes";
import { serverTime } from "@/lib/serverTime";
import { wayName } from "@/lib/trainingLayers";
import type { EnhanceMethod, TrainingProject, TrainingSet } from "@/lib/types";
import { Button, buttonVariants } from "@/components/ui/button";
import { JobPanel, useTrainingJob } from "./JobPanel";
import { NeedsModel, useModelFiles } from "./ModelFiles";
import { shortName } from "./states";
import { imagesHref, useImagesChanged } from "./useImages";

const PART_PX = 128; // the side of the part that is compared, in the image's pixels
const WAYS: { method: EnhanceMethod; about: string }[] = [
  { method: "localsr", about: "Clearer, and close to the original. Recommended." },
  { method: "realesrgan", about: "Sharper, but paints details that are not in the photo. Slow." },
  { method: "bicubic", about: "No AI: larger, but not clearer." },
];
const BYTES_PER_PIXEL = { 2: 1.1, 4: 0.7 }; // of an enhanced image and its part of the map, about

/** Makes the cut photos larger and clearer, and puts them together to one map (backend training_enhance). */
export function Enhance({ images }: { images: TrainingProject }) {
  const qc = useQueryClient();
  const [scale, setScale] = useState<2 | 4>(2);
  const [method, setMethod] = useState<EnhanceMethod>("localsr");
  const key = ["training-images-job", "enhance", images.where, images.source_id, images.group];
  const source = useQuery({
    queryKey: ["training-source", images.where, images.source_id],
    queryFn: () => api.getTrainingSource(images.where, images.source_id),
  });
  const refresh = useImagesChanged();
  const { job, busy } = useTrainingJob(key, () => api.getImagesJob(images, "enhance"), refresh);
  const start = useMutation({
    mutationFn: () => api.enhanceImages(images, method, scale),
    onSuccess: (queued) => qc.setQueryData(key, queued),
  });
  const { ready } = useModelFiles();
  const photo = images.shown.find((s) => s.scale === 1 && (s.layer === "RGB" || s.layer === ""));
  const made = source.data?.sets.filter((s) => s.enhanced && s.group === images.group) ?? [];
  const there = made.some((s) => s.enhanced?.method === method && s.enhanced.scale === scale);
  const usable = method === "bicubic" || ready(method);

  if (!photo)
    return (
      <p className="max-w-2xl text-sm text-muted-foreground">
        There are no colour photos among these images. Only photos can be enhanced: bands and vegetation indices are
        measurements, and an AI that paints would falsify them.
      </p>
    );
  return (
    <div className="max-w-5xl space-y-5">
      <p className="text-sm text-muted-foreground">
        Makes the cut photos larger and clearer, then puts them together to one map. The orthophoto and the images you have
        stay as they are. Labels fit the enhanced images too. Bands and NDVI are not enhanced: they are measurements.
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
        <Compare images={images} photo={photo} scale={scale} />
      </section>
      <section className="space-y-4 rounded-xl border border-border bg-surface p-4 sm:p-5">
        <h2 className="text-sm font-semibold">2. Enhance all {images.images.toLocaleString()} images</h2>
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
          <Button size="lg" disabled={busy || start.isPending || !usable || there} onClick={() => start.mutate()}>
            {busy || start.isPending ? <Loader2 className="animate-spin" /> : <Sparkles />} Enhance all images {scale}×
          </Button>
          <p className="min-w-0 flex-1 basis-64 text-sm text-muted-foreground">
            {there
              ? "These are there already, see below."
              : `Makes images of ${images.size * scale} × ${images.size * scale} pixels and one map of them, in a new folder: about ${fileSize(
                  images.images * (images.size * scale) ** 2 * BYTES_PER_PIXEL[scale],
                )}.`}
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
        {made.map((set) => (
          <EnhancedSet key={set.name} images={images} set={set} onChanged={refresh} />
        ))}
      </section>
    </div>
  );
}

/** One image: click on a place, and see that part of it in every way. */
function Compare({
  images,
  photo,
  scale,
}: {
  images: TrainingProject;
  photo: TrainingProject["shown"][number];
  scale: number;
}) {
  const overview = useQuery({
    queryKey: ["training-labels", images.where, images.source_id, images.group],
    queryFn: () => api.getLabelsOverview(images),
  });
  const all = overview.data?.images ?? [];
  const [at, setAt] = useState<number | null>(null);
  const image = all[at ?? Math.floor(all.length / 2)]; // the first ones lie at the edge of the field
  const size = Math.min(PART_PX, images.size);
  const middle = (images.size - size) / 2;
  const [place, setPlace] = useState({ x: middle, y: middle });
  if (overview.isError) return <p className="text-sm text-problem">{overview.error.message}</p>;
  if (!image) return <Loader2 className="animate-spin text-muted-foreground" size={18} />;
  const url = api.shownImageUrl(images, photo, image.name);
  const share = (v: number) => `${(v / images.size) * 100}%`;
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
        <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
          <span>{shortName(image.name)} · click on a place to compare it</span>
          <Button variant="outline" size="xs" onClick={() => setAt(Math.floor(Math.random() * all.length))}>
            <Shuffle /> Another image
          </Button>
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
        {(["bicubic", "localsr", "realesrgan"] as const).map((method) => (
          <Way key={method} images={images} part={{ name: image.name, method, scale, ...place, size }} />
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
          <NeedsModel id={model.id} className="border-0 bg-transparent p-0 text-xs">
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

function EnhancedSet({ images, set, onChanged }: { images: TrainingProject; set: TrainingSet; onChanged: () => void }) {
  const remove = useMutation({
    mutationFn: () => api.deleteTrainingSet(images.where, images.source_id, set.name),
    onSettled: onChanged,
  });
  const link = cn(buttonVariants({ variant: "outline", size: "sm" }));
  return (
    <div className="space-y-3 rounded-xl border border-border bg-surface p-4">
      <div>
        <h3 className="font-medium break-all">
          {wayName(set.enhanced?.method ?? null)} {set.enhanced?.scale}×{" "}
          <span className="font-normal text-muted-foreground">
            · {set.images.toLocaleString()} images of {set.options.tile_px} × {set.options.tile_px} pixels
          </span>
        </h3>
        <p className="text-xs text-muted-foreground">
          {serverTime(set.made_at)?.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })} · images{" "}
          {fileSize(set.size_bytes)}
          {set.stitched && ` · map ${fileSize(set.stitched.size_bytes)}, ${set.stitched.width.toLocaleString()} × ${set.stitched.height.toLocaleString()} pixels`}
        </p>
        <p className="text-[11px] break-all text-muted-foreground">Folder: {set.folder}</p>
      </div>
      <div className="flex flex-wrap gap-2">
        {set.stitched && (
          <Link href={imagesHref("/training/map", images, { map: set.name })} className={cn(buttonVariants({ size: "sm" }))}>
            <MapIcon /> See it on the map
          </Link>
        )}
        <Link href={imagesHref("/training/annotate", images)} className={link}>
          <SquarePen /> Annotate
        </Link>
        <a href={api.trainingZipUrl(images.where, images.source_id, set.name)} download className={link}>
          <FileArchive /> ZIP of the images
        </a>
        <Button
          variant="outline"
          size="sm"
          disabled={remove.isPending}
          onClick={() => window.confirm(`Delete these enhanced images and their map? Your labels and the other images stay.`) && remove.mutate()}
        >
          {remove.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />} Delete
        </Button>
      </div>
      {remove.error && <p className="text-sm text-problem">{remove.error.message}</p>}
    </div>
  );
}
