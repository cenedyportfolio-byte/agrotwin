"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation } from "@tanstack/react-query";
import { cn } from "cn";
import {
  CheckCircle2,
  ChevronDown,
  FileArchive,
  Loader2,
  Map as MapIcon,
  Shuffle,
  Sparkles,
  SquarePen,
  Trash2,
  TriangleAlert,
} from "lucide-react";
import { api } from "@/lib/api";
import { fileSize } from "@/lib/bytes";
import { serverTime } from "@/lib/serverTime";
import { layerName, layerNames, wayName } from "@/lib/trainingLayers";
import type { TrainingSet, TrainingWhere } from "@/lib/types";
import { Button, buttonVariants } from "@/components/ui/button";
import { imagesHref, useImagesChanged } from "./useImages";

/** From here on the plants of a map count as off their place (pixels). */
const OFF_PX = 1;

/** The images made from one flight or orthophoto: a card for the sets that hold the same images. */
export function TrainingSets({ where, id, sets }: { where: TrainingWhere; id: string; sets: TrainingSet[] }) {
  const changed = useImagesChanged();
  const remove = useMutation({
    mutationFn: async (gone: TrainingSet[]) => {
      let left = 0;
      for (const set of gone) left += (await api.deleteTrainingSet(where, id, set.name)).files_left;
      return left;
    },
    onSettled: changed,
  });
  const groups = new Map<string, TrainingSet[]>();
  for (const set of sets) if (!set.enhanced) groups.set(set.group, [...(groups.get(set.group) ?? []), set]);
  const enhanced = sets.filter((s) => s.enhanced);
  const alone = enhanced.filter((s) => !groups.has(s.group)); // the images they were made from are deleted
  const left = remove.data ?? 0;
  return (
    <section className="space-y-3">
      <h2 className="font-semibold text-sm">3. Your images</h2>
      {sets.length === 0 && <p className="text-sm text-muted-foreground">No images yet. Sets you make show up here.</p>}
      {remove.isError && <p className="text-sm text-problem">{remove.error.message}</p>}
      {left > 0 && (
        <p className="text-sm text-muted-foreground">
          The images are deleted. {left} other {left === 1 ? "file" : "files"} that somebody put there {left === 1 ? "was" : "were"}{" "}
          kept in {remove.variables?.length === 1 ? remove.variables[0].name : "their folders"}.
        </p>
      )}
      {[...groups].map(([group, members]) => (
        <GroupCard
          key={group}
          where={where}
          id={id}
          group={group}
          sets={members}
          enhanced={enhanced.filter((s) => s.group === group)}
          deleting={remove.isPending ? remove.variables : []}
          onDelete={(gone) => {
            const what =
              gone.length === 1
                ? `the ${gone[0].images.toLocaleString()} images of ${gone[0].name}? Your labels are kept.`
                : `the images in these ${gone.length} folders? ${gone.map((s) => s.name).join(", ")}. Your labels are kept.`;
            if (window.confirm(`Delete ${what}`)) remove.mutate(gone);
          }}
        />
      ))}
      {alone.map((set) => (
        <div key={set.name} className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-border bg-surface p-4 text-sm">
          <span className="min-w-0 flex-1 basis-60">
            <span className="break-all">{set.name}</span>{" "}
            <span className="text-xs text-muted-foreground">
              {set.images.toLocaleString()} enhanced images{set.stitched && " and their map"} (
              {fileSize(set.size_bytes + (set.stitched?.size_bytes ?? 0))}). The images they were made from are deleted.
            </span>
          </span>
          <Button
            variant="outline"
            size="sm"
            disabled={remove.isPending}
            onClick={() => window.confirm(`Delete ${set.name}${set.stitched ? ", with its map" : ""}?`) && remove.mutate([set])}
          >
            <Trash2 /> Delete
          </Button>
        </div>
      ))}
    </section>
  );
}

/** What can be done with cut images. */
const NEXT = [
  { href: "/training/annotate", label: "Annotate", icon: SquarePen },
  { href: "/training/enhance", label: "Enhance", icon: Sparkles },
  { href: "/training/map", label: "Map", icon: MapIcon },
];

const FILE_TYPE = { jpg: "JPG", png: "PNG", tif: "TIFF", both: "" };

function GroupCard({
  where,
  id,
  group,
  sets,
  enhanced,
  deleting,
  onDelete,
}: {
  where: TrainingWhere;
  id: string;
  group: string;
  sets: TrainingSet[];
  /** Made from them by an AI (page Enhance). */
  enhanced: TrainingSet[];
  deleting: TrainingSet[];
  onDelete: (sets: TrainingSet[]) => void;
}) {
  // one set of each map to show: the first is its JPG when there is one
  const maps = sets.filter((s, i) => sets.findIndex((other) => other.options.layer === s.options.layer) === i);
  const [first] = sets;
  const { options } = first;
  const about = [
    `${options.tile_px} × ${options.tile_px} px`,
    options.overlap_percent ? `${options.overlap_percent}% overlap` : null,
    options.kind === "added" ? null : options.area === "field" ? "inside the field line" : "the whole map",
    `${first.left_out.toLocaleString()} left out (more than ${options.max_empty_percent}% empty)`,
  ];
  const made = sets.map((s) => s.made_at).sort().at(-1);
  const size = sets.reduce((sum, s) => sum + s.size_bytes, 0);
  const images = { where, source_id: id, group };
  return (
    <div className="rounded-xl border border-border bg-surface p-4 sm:p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="font-medium break-all">
            {group}{" "}
            <span className="font-normal text-muted-foreground">
              · {first.images.toLocaleString()} images{maps.length > 1 && ` of each of ${maps.length} maps`}
            </span>
          </h3>
          <p className="text-xs text-muted-foreground">
            {serverTime(made)?.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })} · {about.filter(Boolean).join(" · ")}
          </p>
        </div>
        <div className="flex gap-2">
          <a
            href={api.trainingZipUrl(where, id, first.name, sets.length > 1)}
            download
            className={cn(buttonVariants({ size: "sm" }))}
            title="All the images in one ZIP file, with a table of where each one lies on the map"
          >
            <FileArchive /> Download {sets.length > 1 ? "all" : "ZIP"} ({fileSize(size)})
          </a>
          <Button variant="outline" size="sm" disabled={deleting.length > 0} onClick={() => onDelete(sets)}>
            {deleting.length > 1 && deleting.includes(first) ? <Loader2 className="animate-spin" /> : <Trash2 />} Delete
            {sets.length > 1 && " all"}
          </Button>
        </div>
      </div>
      {maps.length > 1 ? (
        <>
          <Check maps={maps} sets={sets} />
          <SamePlace where={where} id={id} maps={maps} />
          <p className="text-xs text-muted-foreground">
            <span className="font-medium text-foreground">Labels:</span> a label you draw under Annotate counts for all{" "}
            {maps.length} maps. The images have the same names and show the same ground.
          </p>
        </>
      ) : (
        <Samples where={where} id={id} set={first} />
      )}
      <div className="flex flex-wrap items-center gap-2">
        {NEXT.map(({ href, label, icon: Icon }) => (
          <Link key={href} href={imagesHref(href, images)} className={cn(buttonVariants({ variant: "outline", size: "sm" }))}>
            <Icon /> {label}
          </Link>
        ))}
        {enhanced.length > 0 && (
          <span className="text-xs text-muted-foreground">
            Enhanced: {enhancedText(enhanced)}
          </span>
        )}
      </div>
      <Folders where={where} id={id} sets={sets} deleting={deleting} onDelete={(set) => onDelete([set])} />
    </div>
  );
}

/** "LocalSR (AI) 2×: RGB and NIR" */
function enhancedText(sets: TrainingSet[]): string {
  const ways = new Map<string, Set<string>>();
  for (const { enhanced, options } of sets) {
    const way = `${wayName(enhanced?.method ?? null)} ${enhanced?.scale}×`;
    ways.set(way, (ways.get(way) ?? new Set()).add(options.layer));
  }
  return [...ways].map(([way, layers]) => `${way}: ${layerNames([...layers])}`).join("; ");
}

/** Do the images of the maps match? Their number, size, grid and ground, and where the plants lie. */
function Check({ maps, sets }: { maps: TrainingSet[]; sets: TrainingSet[] }) {
  // one value in all of them; an older set doesn't say all of this
  const agree = (value: (s: TrainingSet) => unknown) => new Set(sets.map(value).filter((v) => v != null)).size <= 1;
  const same = [
    agree((s) => s.images),
    agree((s) => s.columns),
    agree((s) => s.rows),
    agree((s) => s.options.tile_px),
    agree((s) => s.gsd_cm?.toFixed(6)),
  ].every(Boolean);
  const off = maps.filter((s) => (s.shift_px ?? 0) > OFF_PX);
  const rgb = maps.find((s) => s.options.layer === "RGB" || s.options.layer === "");
  return (
    <div className="space-y-2">
      <div className="overflow-x-auto">
        <table className="w-full text-sm tabular-nums">
          <thead>
            <tr className="text-left text-xs whitespace-nowrap text-muted-foreground">
              <th className="py-1 pr-4 font-normal">Map</th>
              <th className="py-1 pr-4 text-right font-normal">Images</th>
              <th className="py-1 pr-4 text-right font-normal">Grid</th>
              <th className="py-1 pr-4 text-right font-normal">Image size</th>
              <th className="py-1 pr-4 text-right font-normal">Each shows</th>
              <th className="py-1 text-right font-normal" title="How far the plants lie from their place in the RGB images: the median of up to 200 squares">
                Plants off from RGB
              </th>
            </tr>
          </thead>
          <tbody>
            {maps.map((s) => (
              <tr key={s.name} className="border-t border-border whitespace-nowrap">
                <td className="py-1.5 pr-4 font-medium">{layerName(s.options.layer)}</td>
                <td className="py-1.5 pr-4 text-right">{s.images.toLocaleString()}</td>
                <td className="py-1.5 pr-4 text-right">{s.columns && s.rows ? `${s.columns} × ${s.rows}` : "–"}</td>
                <td className="py-1.5 pr-4 text-right">
                  {s.options.tile_px} × {s.options.tile_px} px
                </td>
                <td className="py-1.5 pr-4 text-right">{ground(s)}</td>
                <td className={cn("py-1.5 text-right", (s.shift_px ?? 0) > OFF_PX && "text-attention")}>
                  {s === rgb ? "–" : s.shift_px === null ? "not measured" : offText(s)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {same ? (
        <Verdict ok={!off.length}>
          {maps.length === 2 ? "Both" : `All ${maps.length}`} maps have the same number of images, of the same size and the same ground
          {off.length
            ? `, but the plants in ${layerNames(off.map((s) => s.options.layer))} lie more than ${OFF_PX} pixel off. Look at the images below before you use labels from another map there.`
            : "."}
        </Verdict>
      ) : (
        <Verdict ok={false}>The folders do not hold the same images any more. Was something deleted from one of them?</Verdict>
      )}
    </div>
  );
}

function Verdict({ ok, children }: { ok: boolean; children: React.ReactNode }) {
  const Icon = ok ? CheckCircle2 : TriangleAlert;
  return (
    <p className="flex gap-2 text-sm">
      <Icon size={16} className={cn("mt-0.5 shrink-0", ok ? "text-healthy" : "text-attention")} />
      <span>{children}</span>
    </p>
  );
}

/** "5.12 × 5.12 m" */
function ground(set: TrainingSet): string {
  if (!set.gsd_cm) return "–";
  const metres = ((set.gsd_cm * set.options.tile_px) / 100).toFixed(2);
  return `${metres} × ${metres} m`;
}

/** "0.3 px (0.3 cm)" */
function offText({ shift_px, gsd_cm }: TrainingSet): string {
  return shift_px === null ? "" : `${shift_px.toFixed(1)} px${gsd_cm ? ` (${(shift_px * gsd_cm).toFixed(1)} cm)` : ""}`;
}

/** The same square in every map, side by side; under the mouse, the same spot is marked in all of them. */
function SamePlace({ where, id, maps }: { where: TrainingWhere; id: string; maps: TrainingSet[] }) {
  const count = maps[0].samples.length;
  const [at, setAt] = useState(Math.floor(count / 2)); // the first ones lie at the edge of the field
  const [spot, setSpot] = useState<{ left: string; top: string } | null>(null);
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-muted-foreground">
          The same square in every map. Point at a plant: the ring marks the same spot in all of them.
        </p>
        {count > 1 && (
          <Button variant="outline" size="xs" onClick={() => setAt((at + 1) % count)}>
            <Shuffle /> Another square
          </Button>
        )}
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4" onMouseLeave={() => setSpot(null)}>
        {maps.map((set) => (
          <a
            key={set.name}
            href={api.trainingImageUrl(where, id, set.name, set.samples[at], set.made_at)}
            target="_blank"
            rel="noreferrer"
            title={set.samples[at]}
            onMouseMove={(e) => {
              const box = e.currentTarget.getBoundingClientRect();
              setSpot({
                left: `${((e.clientX - box.left) / box.width) * 100}%`,
                top: `${((e.clientY - box.top) / box.height) * 100}%`,
              });
            }}
            className="relative block aspect-square overflow-hidden rounded-md border border-border bg-surface-2"
          >
            <Picture where={where} id={id} set={set} file={set.samples[at]} />
            <span className="absolute top-1 left-1 rounded bg-black/60 px-1.5 py-0.5 text-[11px] text-white">
              {layerName(set.options.layer)}
            </span>
            {spot && (
              <span
                style={spot}
                className="pointer-events-none absolute size-5 -translate-1/2 rounded-full border-2 border-yellow-300 shadow-[0_0_0_1px_rgba(0,0,0,0.6)]"
              />
            )}
          </a>
        ))}
      </div>
    </div>
  );
}

function Samples({ where, id, set }: { where: TrainingWhere; id: string; set: TrainingSet }) {
  return (
    <div className="grid grid-cols-4 gap-2 sm:grid-cols-8">
      {set.samples.map((file) => (
        <a
          key={file}
          href={api.trainingImageUrl(where, id, set.name, file, set.made_at)}
          target="_blank"
          rel="noreferrer"
          title={file}
          className="block aspect-square overflow-hidden rounded-md border border-border bg-surface-2"
        >
          <Picture where={where} id={id} set={set} file={file} />
        </a>
      ))}
    </div>
  );
}

function Picture({ where, id, set, file }: { where: TrainingWhere; id: string; set: TrainingSet; file: string }) {
  return (
    /* eslint-disable-next-line @next/next/no-img-element */
    <img
      src={api.trainingImageUrl(where, id, set.name, file, set.made_at, true)}
      alt={`${layerName(set.options.layer)}: ${file}`}
      loading="lazy"
      decoding="async"
      className="size-full object-cover"
    />
  );
}

/** Each folder on its own. */
function Folders({
  where,
  id,
  sets,
  deleting,
  onDelete,
}: {
  where: TrainingWhere;
  id: string;
  sets: TrainingSet[];
  deleting: TrainingSet[];
  onDelete: (set: TrainingSet) => void;
}) {
  const path = <p className="text-[11px] text-muted-foreground break-all">Folder: {parentOf(sets)}</p>;
  if (sets.length === 1) return path;
  return (
    <details className="group text-sm" open={sets.length === 2}>
      <summary className="flex w-fit cursor-pointer list-none items-center gap-1 text-muted-foreground hover:text-foreground">
        <ChevronDown size={14} className="transition-transform group-open:rotate-180" /> {sets.length} folders
      </summary>
      <ul className="my-2">
        {sets.map((set) => (
          <li key={set.name} className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-border py-1.5">
            <span className="min-w-0 flex-1 basis-48 break-all">
              {set.name}{" "}
              <span className="text-xs whitespace-nowrap text-muted-foreground">
                {FILE_TYPE[set.options.format]}
                {set.options.format === "jpg" && ` (quality ${set.options.quality})`} · {set.images.toLocaleString()} images
              </span>
            </span>
            <span className="flex gap-1.5">
              <a
                href={api.trainingZipUrl(where, id, set.name)}
                download
                className={cn(buttonVariants({ variant: "outline", size: "xs" }))}
              >
                <FileArchive /> ZIP ({fileSize(set.size_bytes)})
              </a>
              <Button
                variant="outline"
                size="xs"
                aria-label={`Delete ${set.name}`}
                disabled={deleting.length > 0}
                onClick={() => onDelete(set)}
              >
                {deleting.length === 1 && deleting[0].name === set.name ? <Loader2 className="animate-spin" /> : <Trash2 />}
              </Button>
            </span>
          </li>
        ))}
      </ul>
      {path}
    </details>
  );
}

/** The folder they are in; a set alone: its own. */
function parentOf(sets: TrainingSet[]): string {
  return sets.length === 1 ? sets[0].folder : sets[0].folder.replace(/[\\/][^\\/]*$/, "");
}
