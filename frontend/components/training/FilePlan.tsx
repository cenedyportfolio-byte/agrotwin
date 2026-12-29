"use client";

import { useState } from "react";
import { cn } from "cn";
import { UploadCloud } from "lucide-react";
import { fileSize } from "@/lib/bytes";
import { BANDS_AND_INDICES, guessLayer, indicesToMake, layerName, layerNames, OTHER_MAPS } from "@/lib/trainingLayers";
import type { TrainingOrthophoto } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SELECT } from "./styles";

/** A file to copy to AgroTwin: an orthophoto of its own (`layer` null), or a band or other map of one. */
export interface ToAdd {
  file: File;
  filename: string;
  layer: string | null;
}

interface Planned {
  file: File;
  /** RGB, one of MAPS, OTHER, SKIP; null: not said yet. */
  role: string | null;
  /** The name of an OTHER map. */
  name: string;
}

const MAPS = [...BANDS_AND_INDICES, ...OTHER_MAPS];

function plan(files: File[], fresh: boolean): Planned[] {
  const guesses = files.map((file) => guessLayer(file.name));
  // DJI Terra: result.tif is the RGB map of result_NIR.tif
  if (fresh && !guesses.includes("RGB") && guesses.filter((g) => g === null).length === 1) guesses[guesses.indexOf(null)] = "RGB";
  return files.map((file, i) => {
    const guess = guesses[i];
    const known = guess === null || ["RGB", ...MAPS].includes(guess);
    return { file, role: known ? guess : "OTHER", name: known ? "" : guess };
  });
}

/** "RGB_Detailed.tif" -> "Detailed": the images' folders get RGB, NIR, ... behind the name. */
function orthophotoName(filename: string): string {
  const name = filename.replace(/\.tiff?$/i, "");
  return name.replace(/(^|[^a-z0-9])RGB(?![a-z0-9])/i, "").replace(/^[\s_.-]+|[\s_.-]+$/g, "") || name;
}

function problemOf(plans: Planned[], onto: TrainingOrthophoto | null): string | null {
  const layers = plans.filter((p) => p.role !== "SKIP").map((p) => (p.role === "OTHER" ? p.name : p.role));
  if (layers.includes(null)) return "Choose what each file is.";
  if (layers.includes("")) return "Give the other map a short name, such as SAVI.";
  if (!layers.length) return "None of the files is to be added.";
  const twice = layers.find((layer, i) => layers.indexOf(layer) !== i);
  if (twice === "RGB") return "Two files are the RGB orthophoto. Add the maps of one field at a time.";
  if (twice) return `Two files are ${layerName(twice)}. Add only one of them.`;
  if (layers.includes("RGB")) return null;
  if (!onto) return "Bands and indices are laid on an RGB orthophoto. Add that file with them, or choose the orthophoto above first.";
  const there = layers.find((layer) => layer && onto.layers.includes(layer));
  return there ? `${onto.id} has a ${layerName(there)} map already. Remove that one first.` : null;
}

/** Files chosen from the disk: which map of the field each one is, and what they are added to. */
export function FilePlan({
  files,
  fresh,
  onto,
  onAdd,
  onCancel,
}: {
  files: File[];
  /** A new orthophoto is wanted, not maps for one that is there. */
  fresh: boolean;
  /** Gets the maps that come without an RGB orthophoto. */
  onto: TrainingOrthophoto | null;
  onAdd: (files: ToAdd[], to: string | null) => void;
  onCancel: () => void;
}) {
  const [plans, setPlans] = useState(() => plan(files, fresh));
  const [ownName, setOwnName] = useState<string | null>(null);
  const edit = (at: number, part: Partial<Planned>) => setPlans((all) => all.map((p, i) => (i === at ? { ...p, ...part } : p)));

  const rgb = plans.find((p) => p.role === "RGB");
  const name = ownName ?? (rgb ? orthophotoName(rgb.file.name) : "");
  const problem = problemOf(plans, onto) ?? (rgb && !name.trim() ? "Give the orthophoto a name." : null);
  const count = plans.filter((p) => p.role !== "SKIP").length;
  const coming = plans.flatMap((p) => p.role ?? []);
  const there = rgb ? [] : (onto?.layers ?? []);
  const made = indicesToMake([...there, ...coming]).filter((index) => !indicesToMake(there).includes(index));

  return (
    <form
      className="space-y-3 rounded-lg border border-border bg-surface-2 p-3 text-sm sm:p-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (problem) return;
        const added = plans
          .filter((p) => p.role !== "SKIP" && p !== rgb)
          .map((p) => ({ file: p.file, filename: p.file.name, layer: p.role === "OTHER" ? p.name : p.role }));
        if (rgb) onAdd([{ file: rgb.file, filename: `${name.replace(/[\\/]/g, "-")}.tif`, layer: null }, ...added], null);
        else if (onto) onAdd(added, onto.id);
      }}
    >
      <p className="font-medium">{files.length > 1 ? "What are these files?" : "What is this file?"}</p>
      <ul className="space-y-2">
        {plans.map((p, i) => (
          <li key={i} className="flex flex-wrap items-center gap-2">
            <span className={cn("min-w-0 flex-1 basis-48 break-all", p.role === "SKIP" && "text-muted-foreground line-through")}>
              {p.file.name} <span className="whitespace-nowrap text-xs text-muted-foreground">{fileSize(p.file.size)}</span>
            </span>
            <select
              aria-label={`What ${p.file.name} is`}
              value={p.role ?? ""}
              onChange={(e) => edit(i, { role: e.target.value })}
              className={cn(SELECT, "bg-surface", !p.role && "border-attention")}
            >
              {!p.role && <option value="">Choose…</option>}
              <option value="RGB">RGB orthophoto</option>
              {MAPS.map((layer) => (
                <option key={layer} value={layer}>
                  {layerName(layer)}
                </option>
              ))}
              <option value="OTHER">Another index or map</option>
              <option value="SKIP">Don&apos;t add it</option>
            </select>
            {p.role === "OTHER" && (
              <Input
                aria-label={`Short name of ${p.file.name}`}
                placeholder="SAVI"
                value={p.name}
                maxLength={20}
                onChange={(e) => edit(i, { name: e.target.value.toUpperCase().replace(/[^A-Z0-9]+/g, "_") })}
                className="h-9 w-28 bg-surface"
              />
            )}
          </li>
        ))}
      </ul>
      {rgb ? (
        <label className="block space-y-1.5">
          <span className="block font-medium">Name of the orthophoto</span>
          <Input value={name} maxLength={80} onChange={(e) => setOwnName(e.target.value)} className="h-9 bg-surface" />
        </label>
      ) : (
        onto && count > 0 && (
          <p className="text-xs text-muted-foreground">
            Added to <span className="font-medium text-foreground">{onto.id}</span>, to be cut on the same squares as its RGB map.
          </p>
        )
      )}
      {!problem && made.length > 0 && (
        <p className="text-xs text-muted-foreground">
          AgroTwin makes {layerNames(made)} from the bands, as for a flight.
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" size="lg" disabled={!!problem}>
          <UploadCloud /> {count === 1 ? "Add the file" : `Add ${count} files`}
        </Button>
        <Button type="button" variant="outline" size="lg" onClick={onCancel}>
          Cancel
        </Button>
        {problem && <span className="min-w-0 flex-1 basis-48 text-xs text-muted-foreground">{problem}</span>}
      </div>
    </form>
  );
}
