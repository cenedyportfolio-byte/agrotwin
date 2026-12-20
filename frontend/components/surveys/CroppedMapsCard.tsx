"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { cn } from "cn";
import { Crop, Download, FileArchive, Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { serverTime } from "@/lib/serverTime";
import type { CroppedMap } from "@/lib/types";
import { Button, buttonVariants } from "@/components/ui/button";

const KINDS: { kind: CroppedMap["kind"]; title: string }[] = [
  { kind: "detailed", title: "Detailed map" },
  { kind: "quick", title: "Quick map" },
];

function size(bytes: number): string {
  return bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;
}

/** Staff: the copies of the flight's maps cut along the field outline, for making
 * datasets. The field map keeps showing the full maps. */
export function CroppedMapsCard({ surveyId, busy }: { surveyId: string; busy: boolean }) {
  const qc = useQueryClient();
  const { data, isError } = useQuery({ queryKey: ["cropped-maps", surveyId], queryFn: () => api.listCroppedMaps(surveyId) });
  const crop = useMutation({
    mutationFn: () => api.cropMaps(surveyId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["job", surveyId] }),
  });
  // a job just finished: it may have made new copies
  useEffect(() => {
    if (!busy) qc.invalidateQueries({ queryKey: ["cropped-maps", surveyId] });
  }, [busy, qc, surveyId]);

  const files = data ?? [];
  return (
    <div className="rounded-xl border border-border bg-surface p-4 sm:p-5 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 font-semibold text-sm">
          <Crop size={16} className="text-brand" /> Cropped maps
          <span className="font-normal text-muted-foreground">(for datasets)</span>
        </h2>
        <div className="flex flex-wrap gap-2">
          {files.length > 0 && (
            <a
              href={api.croppedZipUrl(surveyId)}
              download
              className={cn(buttonVariants({ variant: "outline", size: "sm" }))}
              title="One ZIP file with all the cropped maps below"
            >
              <FileArchive /> Download all ({size(files.reduce((sum, f) => sum + f.size_bytes, 0))})
            </a>
          )}
          <Button
            size="sm"
            variant="outline"
            onClick={() => crop.mutate()}
            disabled={busy || crop.isPending || !data}
            title="Cut copies of this flight's maps along the field outline (background job, a few minutes). The full maps stay as they are."
          >
            {crop.isPending ? <Loader2 className="animate-spin" /> : <Crop />}
            {files.length > 0 ? "Crop again" : "Crop the maps"}
          </Button>
        </div>
      </div>
      <p className="text-xs text-muted-foreground">
        Copies cut along the green field outline. The field map still shows the full maps.
      </p>
      {isError && <div className="text-sm text-problem">The list of cropped maps could not be loaded.</div>}
      {crop.isError && <div className="text-sm text-problem">{(crop.error as Error).message}</div>}
      {KINDS.map(({ kind, title }) => {
        const maps = files.filter((f) => f.kind === kind);
        if (maps.length === 0) return null;
        return (
          <div key={kind} className="space-y-1.5">
            <h3 className="text-xs font-medium">
              {title}{" "}
              <span className="font-normal text-muted-foreground">
                cropped {serverTime(maps[0].made_at)?.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}
              </span>
            </h3>
            <div className="grid grid-cols-2 @md:grid-cols-3 @2xl:grid-cols-4 @4xl:grid-cols-5 @6xl:grid-cols-6 gap-2">
              {maps.map((f) => (
                // a new cut is a new tile, which tries its picture again
                <MapTile key={`${f.filename} ${f.made_at}`} surveyId={surveyId} map={f} />
              ))}
            </div>
            <div className="text-[11px] text-muted-foreground break-all">Folder: {maps[0].folder}</div>
          </div>
        );
      })}
    </div>
  );
}

/** One cropped map: its picture opens large in a new tab, the line below downloads the file. */
function MapTile({ surveyId, map }: { surveyId: string; map: CroppedMap }) {
  const [noPicture, setNoPicture] = useState(false);
  const picture = api.croppedMapPreviewUrl(surveyId, map);
  const name = map.layer.replaceAll("_", " ");
  return (
    <div className="overflow-hidden rounded-lg border border-border">
      {noPicture ? (
        <div className="grid aspect-[4/3] place-items-center bg-surface-2 text-xs text-muted-foreground">No picture</div>
      ) : (
        <a
          href={picture}
          target="_blank"
          rel="noreferrer"
          title={`Open a larger picture of ${name}`}
          className="block aspect-[4/3] bg-surface-2 p-1"
        >
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={picture}
            alt={`${name}, ${map.kind} map, cropped`}
            loading="lazy"
            decoding="async"
            onError={() => setNoPicture(true)}
            className="size-full object-contain"
          />
        </a>
      )}
      <a
        href={api.croppedMapUrl(surveyId, map.filename)}
        download
        title={`Download ${map.filename}`}
        className="flex items-center gap-1.5 border-t border-border px-2 py-1.5 text-xs hover:bg-surface-2"
      >
        <Download size={12} className="shrink-0 text-muted-foreground" />
        <span className="truncate">{name}</span>
        <span className="ml-auto shrink-0 text-muted-foreground tabular-nums">{size(map.size_bytes)}</span>
      </a>
    </div>
  );
}
