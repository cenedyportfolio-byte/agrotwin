"use client";

import Link from "next/link";
import { Loader2 } from "lucide-react";
import { cn } from "cn";
import type { TrainingProject } from "@/lib/types";
import { SELECT } from "./styles";
import { useImages } from "./useImages";

const KINDS = [
  { where: "flights", label: "From a flight" },
  { where: "orthophotos", label: "From my disk" },
] as const;

/** Says which cut images a page works on, and shows the page for them. */
export function ImagesChooser({ children }: { children: (images: TrainingProject) => React.ReactNode }) {
  const { list, images, choose } = useImages();
  if (list.isError) return <p className="text-sm text-problem">{list.error.message}</p>;
  if (!list.data) return <Loader2 className="animate-spin text-muted-foreground" size={18} />;
  if (!images)
    return (
      <p className="text-sm text-muted-foreground">
        There are no cut images yet.{" "}
        <Link href="/training" className="font-medium text-brand underline-offset-4 hover:underline">
          Cut an orthophoto into images
        </Link>{" "}
        first.
      </p>
    );
  const at = list.data.indexOf(images);
  return (
    <>
      <label className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <span className="font-medium">Images</span>
        <select
          value={at}
          onChange={(e) => choose(list.data[Number(e.target.value)])}
          className={cn(SELECT, "min-w-0 flex-1 basis-72 sm:max-w-xl")}
        >
          {KINDS.map(({ where, label }) => {
            const mine = list.data.filter((p) => p.where === where);
            return (
              mine.length > 0 && (
                <optgroup key={where} label={label}>
                  {mine.map((p) => (
                    <option key={`${p.source_id} ${p.group}`} value={list.data.indexOf(p)}>
                      {p.source_name === p.group ? p.group : `${p.source_name} · ${p.group}`} ({p.images.toLocaleString()} images)
                    </option>
                  ))}
                </optgroup>
              )
            );
          })}
        </select>
      </label>
      <div key={`${images.where} ${images.source_id} ${images.group}`} className="space-y-5">
        {children(images)}
      </div>
    </>
  );
}
