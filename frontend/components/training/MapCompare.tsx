"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { Globe, Loader2 } from "lucide-react";
import { cn } from "cn";
import { api } from "@/lib/api";
import { enhancedName, layerName } from "@/lib/trainingLayers";
import type { TrainingMapLayer, TrainingProject } from "@/lib/types";
import { buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { PhotoMap } from "./PhotoMap";
import { SELECT } from "./styles";
import { imagesHref } from "./useImages";

function mapName(map: TrainingMapLayer): string {
  const name = map.method ? enhancedName(map.layer, map.method, map.scale) : layerName(map.layer);
  return map.gsd_cm ? `${name} (${map.gsd_cm.toFixed(2)} cm per pixel)` : name;
}

function MapOptions({ maps }: { maps: TrainingMapLayer[] }) {
  return [
    { title: "Orthophotos, as they are", some: maps.filter((m) => !m.method) },
    { title: "Enhanced", some: maps.filter((m) => m.method) },
  ].map(
    ({ title, some }) =>
      some.length > 0 && (
        <optgroup key={title} label={title}>
          {some.map((m) => (
            <option key={m.id} value={m.id}>
              {mapName(m)}
            </option>
          ))}
        </optgroup>
      ),
  );
}

/** The enhanced images, put together, next to the orthophotos they were cut from. */
export function MapCompare({ images }: { images: TrainingProject }) {
  const router = useRouter();
  const asked = useSearchParams().get("map");
  const maps = useQuery({
    queryKey: ["training-maps", images.where, images.source_id, images.group],
    queryFn: () => api.listTrainingMaps(images),
  });
  const overview = useQuery({
    queryKey: ["training-labels", images.where, images.source_id, images.group],
    queryFn: () => api.getLabelsOverview(images),
  });
  const labels = useQuery({
    queryKey: ["training-labels-map", images.where, images.source_id, images.group],
    queryFn: () => api.getLabelsOnMap(images),
  });
  const [left, setLeft] = useState<string | null>(null);
  const [right, setRight] = useState<string | null>(asked); // "": only one map
  const [squares, setSquares] = useState(false);
  const [withLabels, setWithLabels] = useState(true);

  if (maps.isError) return <p className="text-sm text-problem">{maps.error.message}</p>;
  if (!maps.data) return <Loader2 className="animate-spin text-muted-foreground" size={18} />;
  const byId = (id: string | null) => maps.data.find((m) => m.id === id);
  // one of them was chosen: the other one shows the same band or index
  const first = byId(left) ?? maps.data.find((m) => !m.method && m.layer === byId(right)?.layer) ?? maps.data[0];
  if (!first) return <p className="text-sm text-muted-foreground">The map these images were cut from is not there any more.</p>;
  const enhanced = maps.data.filter((m) => m.method);
  const second = right === "" ? null : (byId(right) ?? enhanced.findLast((m) => m.layer === first.layer) ?? enhanced[0] ?? null);
  const count = labels.data?.shapes.length ?? 0;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
        <label className="flex max-w-full min-w-0 items-center gap-2">
          <span className="text-muted-foreground">{second ? "Left" : "Map"}</span>
          <select value={first.id} onChange={(e) => setLeft(e.target.value)} className={cn(SELECT, "min-w-0")}>
            <MapOptions maps={maps.data} />
          </select>
        </label>
        {maps.data.length > 1 && (
          <label className="flex max-w-full min-w-0 items-center gap-2">
            <span className="text-muted-foreground">Right</span>
            <select value={second?.id ?? ""} onChange={(e) => setRight(e.target.value)} className={cn(SELECT, "min-w-0")}>
              <option value="">Nothing: one map only</option>
              <MapOptions maps={maps.data} />
            </select>
          </label>
        )}
        <label className="flex cursor-pointer items-center gap-2">
          <Checkbox checked={withLabels} onCheckedChange={(on) => setWithLabels(on === true)} /> Labels ({count.toLocaleString()})
        </label>
        <label className="flex cursor-pointer items-center gap-2">
          <Checkbox checked={squares} onCheckedChange={(on) => setSquares(on === true)} /> Images
        </label>
        {images.field_id && second?.method && (
          <Link
            href={`/fields/${images.field_id}/digital-twin?${new URLSearchParams({ survey: images.source_id, enhanced: second.id })}`}
            className={cn(buttonVariants({ variant: "outline", size: "sm" }), "sm:ml-auto")}
          >
            <Globe /> On the field map
          </Link>
        )}
      </div>
      {enhanced.length === 0 && (
        <p className="text-sm text-muted-foreground">
          {maps.data.length > 1 ? "These are the orthophotos as they are. To compare them with clearer ones," : "This is the orthophoto. To compare it with a clearer one,"}{" "}
          <Link href={imagesHref("/training/enhance", images)} className="font-medium text-brand underline-offset-4 hover:underline">
            enhance the images
          </Link>{" "}
          first.
        </p>
      )}
      <PhotoMap
        images={images}
        map={first}
        compare={second}
        size={images.size}
        squares={squares ? overview.data?.images : undefined}
        labels={withLabels ? labels.data : null}
        onOpen={squares ? (image) => router.push(imagesHref("/training/annotate", images, { image: image.name })) : undefined}
        className="h-[55dvh] min-h-72 sm:h-[70dvh]"
      />
      <p className="text-xs text-muted-foreground">
        Turn the wheel, or use two fingers, to zoom. {second && "Move the white line to compare. "}
        {squares && "Click on an image to label it."}
      </p>
    </div>
  );
}
