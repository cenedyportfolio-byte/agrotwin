"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { cn } from "cn";
import { FileArchive, Loader2, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { fileSize } from "@/lib/bytes";
import { serverTime } from "@/lib/serverTime";
import type { TrainingSet, TrainingWhere } from "@/lib/types";
import { Button, buttonVariants } from "@/components/ui/button";

/** The sets of training images made from one flight or orthophoto. */
export function TrainingSets({ where, id, sets }: { where: TrainingWhere; id: string; sets: TrainingSet[] }) {
  const qc = useQueryClient();
  const remove = useMutation({
    mutationFn: (name: string) => api.deleteTrainingSet(where, id, name),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["training-source", where, id] });
      qc.invalidateQueries({ queryKey: ["training-estimate", where, id] }); // a folder's name may be free again
    },
  });
  const left = remove.data?.files_left ?? 0;
  return (
    <section className="space-y-3">
      <h2 className="font-semibold text-sm">3. Your images</h2>
      {sets.length === 0 && <p className="text-sm text-muted-foreground">No images yet. Sets you make show up here.</p>}
      {remove.isError && <p className="text-sm text-problem">{remove.error.message}</p>}
      {left > 0 && (
        <p className="text-sm text-muted-foreground">
          The images of {remove.variables} are deleted. {left} other {left === 1 ? "file" : "files"} in its folder, such
          as labels, {left === 1 ? "was" : "were"} kept.
        </p>
      )}
      {sets.map((set) => (
        <SetCard
          key={`${set.name} ${set.made_at}`}
          where={where}
          id={id}
          set={set}
          deleting={remove.isPending && remove.variables === set.name}
          onDelete={() => {
            if (window.confirm(`Delete the ${set.images.toLocaleString()} images of ${set.name}? Labels you saved in its folder are kept.`))
              remove.mutate(set.name);
          }}
        />
      ))}
    </section>
  );
}

function SetCard({
  where,
  id,
  set,
  deleting,
  onDelete,
}: {
  where: TrainingWhere;
  id: string;
  set: TrainingSet;
  deleting: boolean;
  onDelete: () => void;
}) {
  const { options } = set;
  const about = [
    `${options.tile_px} × ${options.tile_px} px`,
    options.format === "jpg" ? `JPG (quality ${options.quality})` : options.format === "png" ? "PNG" : "TIFF",
    options.overlap_percent ? `${options.overlap_percent}% overlap` : null,
    options.kind === "added" ? null : options.area === "field" ? "inside the field line" : "the whole map",
    `${set.left_out.toLocaleString()} left out (more than ${options.max_empty_percent}% empty)`,
  ];
  return (
    <div className="rounded-xl border border-border bg-surface p-4 sm:p-5 space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="font-medium break-all">
            {set.name} <span className="font-normal text-muted-foreground">· {set.images.toLocaleString()} images</span>
          </h3>
          <p className="text-xs text-muted-foreground">
            {serverTime(set.made_at)?.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })} ·{" "}
            {about.filter(Boolean).join(" · ")}
          </p>
        </div>
        <div className="flex gap-2">
          <a
            href={api.trainingZipUrl(where, id, set.name)}
            download
            className={cn(buttonVariants({ size: "sm" }))}
            title="All the images in one ZIP file, with a table of where each one lies on the map"
          >
            <FileArchive /> Download ZIP ({fileSize(set.size_bytes)})
          </a>
          <Button variant="outline" size="sm" disabled={deleting} onClick={onDelete}>
            {deleting ? <Loader2 className="animate-spin" /> : <Trash2 />} Delete
          </Button>
        </div>
      </div>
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
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={api.trainingImageUrl(where, id, set.name, file, set.made_at, true)}
              alt={file}
              loading="lazy"
              decoding="async"
              className="size-full object-cover"
            />
          </a>
        ))}
      </div>
      <p className="text-[11px] text-muted-foreground break-all">Folder: {set.folder}</p>
    </div>
  );
}
