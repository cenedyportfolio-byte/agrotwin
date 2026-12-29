"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { cn } from "cn";
import { Loader2, Plus, Trash2, UploadCloud, X } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { fileSize } from "@/lib/bytes";
import { guessLayer, indicesToMake, layerName, layerNames } from "@/lib/trainingLayers";
import type { TrainingOrthophoto } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { FilePlan, type ToAdd } from "./FilePlan";
import { SELECT } from "./styles";

const CHIP = "inline-flex h-6 items-center gap-1 rounded-full border border-border bg-surface-2 px-2.5";

/** The orthophotos added from somebody's disk: choose one, add one with its bands and indices, delete one. */
export function AddedOrthophotos({
  list,
  id,
  onChoose,
}: {
  list: TrainingOrthophoto[];
  id: string | null;
  onChoose: (id: string | null) => void;
}) {
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const fresh = useRef(true); // the files asked for are a new orthophoto, not maps for the chosen one
  const cancel = useRef<AbortController | null>(null);
  const [asked, setAsked] = useState<{ files: File[]; fresh: boolean } | null>(null); // what are these files?
  const [at, setAt] = useState({ file: 0, share: 0 }); // which file is being copied, and how much of it is there
  const [making, setMaking] = useState<string[]>([]); // the indices being made from the bands
  useEffect(() => () => cancel.current?.abort(), []); // the page is left: nobody waits for it any more

  const refresh = () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: ["training-orthophotos"] }),
      qc.invalidateQueries({ queryKey: ["training-source", "orthophotos"] }),
      // counted again when the form asks: now it would still ask for a map that was just removed
      qc.invalidateQueries({ queryKey: ["training-estimate", "orthophotos"], refetchType: "none" }),
    ]);
  /** Makes these indices from the bands, all at once; returns what the server said about those it could not make. */
  const makeIndices = async (owner: string, indices: string[], signal: AbortSignal): Promise<string[]> => {
    setMaking(indices);
    try {
      const made = await Promise.allSettled(indices.map((index) => api.makeTrainingIndex(owner, index, signal)));
      return made.flatMap((m) => (m.status === "rejected" && m.reason instanceof ApiError ? [m.reason.message] : []));
    } finally {
      setMaking([]);
    }
  };
  /** Copies the files one after the other; returns what the server said about those it did not take. */
  const add = useMutation({
    mutationFn: async ({ files, to }: { files: ToAdd[]; to: string | null }) => {
      const { signal } = (cancel.current = new AbortController());
      const refused: string[] = [];
      let owner = to;
      let layers = list.find((o) => o.id === to)?.layers ?? [];
      const before = indicesToMake(layers); // somebody took these away, or left them
      try {
        for (const [i, { file, filename, layer }] of files.entries()) {
          setAt({ file: i, share: 0 });
          const about = layer !== null && owner !== null ? { filename, belongs_to: owner, layer } : { filename };
          try {
            const added = await api.addTrainingOrthophoto(file, about, (share) => setAt({ file: i, share }), signal);
            owner = added.id;
            layers = added.layers;
          } catch (err) {
            // one map that doesn't fit: the others may. Without the orthophoto there is nothing to add them to
            if (signal.aborted || !(err instanceof ApiError) || layer === null) throw err;
            refused.push(`${file.name} was not added. ${err.message}`);
          }
        }
        // as a flight has them; not in place of files of the same indices, which are all here by now
        const indices = indicesToMake(layers).filter((index) => !before.includes(index));
        if (owner && indices.length) refused.push(...(await makeIndices(owner, indices, signal)));
      } finally {
        await refresh();
        if (owner) onChoose(owner);
      }
      return refused;
    },
  });
  const remove = useMutation({
    mutationFn: (gone: string) => api.deleteTrainingOrthophoto(gone),
    onSuccess: () => {
      onChoose(null);
      qc.invalidateQueries({ queryKey: ["training-orthophotos"] });
    },
  });
  const takeAway = useMutation({
    mutationFn: (gone: { id: string; layer: string }) => api.deleteTrainingLayer(gone.id, gone.layer),
    onSettled: refresh,
  });

  const makeMissing = useMutation({
    mutationFn: ({ id: owner, indices }: { id: string; indices: string[] }) =>
      makeIndices(owner, indices, (cancel.current = new AbortController()).signal),
    onSettled: refresh,
  });

  const chosen = list.find((o) => o.id === id) ?? null;
  const missing = chosen?.is_rgb ? indicesToMake(chosen.layers) : [];
  const choose = (newOne: boolean) => {
    fresh.current = newOne;
    input.current?.click();
  };
  const start = (files: ToAdd[], to: string | null) => {
    setAsked(null);
    setAt({ file: 0, share: 0 });
    add.mutate({ files, to });
  };
  const cancelled = add.isError && add.error.name === "AbortError";
  const idle = !add.isPending && !makeMissing.isPending && !asked;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        {list.length > 0 && (
          <>
            <select
              aria-label="Orthophoto"
              value={id ?? ""}
              onChange={(e) => onChoose(e.target.value)}
              className={cn(SELECT, "min-w-0 flex-1 basis-60")}
            >
              {list.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.id} · {fileSize(o.size_bytes)}
                </option>
              ))}
            </select>
            <Button
              variant="outline"
              size="lg"
              disabled={!id || remove.isPending}
              onClick={() => {
                if (id && window.confirm(`Delete "${id}" from AgroTwin, with all the images cut from it? The files on your disk stay.`))
                  remove.mutate(id);
              }}
            >
              {remove.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />} Delete
            </Button>
          </>
        )}
        <Button size="lg" disabled={!idle} onClick={() => choose(true)}>
          <UploadCloud /> Add an orthophoto
        </Button>
        <input
          ref={input}
          type="file"
          accept=".tif,.tiff"
          multiple
          aria-label="Orthophoto files"
          className="hidden"
          onChange={(e) => {
            const files = [...(e.target.files ?? [])];
            e.target.value = ""; // the same file can be chosen again
            const [file] = files;
            if (!file) return;
            const plain = files.length === 1 && fresh.current && [null, "RGB"].includes(guessLayer(file.name));
            if (plain) start([{ file, filename: file.name, layer: null }], null);
            else setAsked({ files, fresh: fresh.current });
          }}
        />
      </div>
      {chosen && !asked && (
        chosen.is_rgb ? (
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <span className={CHIP}>RGB</span>
            {chosen.layers.map((layer) => (
              <span key={layer} className={CHIP}>
                {layerName(layer)}
                <button
                  type="button"
                  aria-label={`Remove the ${layerName(layer)} map`}
                  title="Remove this map"
                  disabled={takeAway.isPending}
                  onClick={() => {
                    if (window.confirm(`Remove the ${layerName(layer)} map from "${chosen.id}"? The images cut from it stay, and so does the file on your disk.`))
                      takeAway.mutate({ id: chosen.id, layer });
                  }}
                  className="-mr-1 rounded-full p-0.5 text-muted-foreground hover:text-foreground disabled:opacity-50"
                >
                  <X size={12} />
                </button>
              </span>
            ))}
            <Button size="xs" variant="outline" disabled={!idle} onClick={() => choose(false)} className="rounded-full">
              <Plus /> Add bands or indices
            </Button>
            {missing.length > 0 && idle && (
              <Button
                size="xs"
                variant="outline"
                onClick={() => makeMissing.mutate({ id: chosen.id, indices: missing })}
                className="rounded-full"
              >
                <Plus /> Make {layerNames(missing)} from the bands
              </Button>
            )}
          </div>
        ) : (
          <p className="text-xs text-muted-foreground">
            To cut a band on the same squares as the RGB images, choose the RGB orthophoto here and add the band to it.
          </p>
        )
      )}
      {asked && (
        <FilePlan
          files={asked.files}
          fresh={asked.fresh}
          onto={chosen?.is_rgb ? chosen : null}
          onAdd={start}
          onCancel={() => setAsked(null)}
        />
      )}
      {making.length > 0 ? (
        <p className="text-sm" aria-live="polite">
          <Loader2 className="inline animate-spin" size={14} /> Making {layerNames(making)} from the bands…
        </p>
      ) : (
        add.isPending && <Copying files={add.variables.files.map((f) => f.file)} at={at} onCancel={() => cancel.current?.abort()} />
      )}
      {add.isError && !cancelled && <p className="text-sm text-problem">{add.error.message}</p>}
      {[...(add.data ?? []), ...(makeMissing.data ?? [])].map((text) => (
        <p key={text} className="text-sm text-problem">
          {text}
        </p>
      ))}
      {remove.isError && <p className="text-sm text-problem">{remove.error.message}</p>}
      {takeAway.isError && <p className="text-sm text-problem">{takeAway.error.message}</p>}
      {idle && (
        <p className="text-xs text-muted-foreground">
          TIFF files (.tif) from OpenDroneMap, WebODM, Metashape, Pix4D or DJI Terra, of any size. Choose the RGB
          orthophoto together with its bands and vegetation indices to get the same squares of all of them. NDVI, NDRE
          and GNDVI are made from the bands when they are not among the files. AgroTwin makes its own copies; the files
          on your disk stay as they are.
        </p>
      )}
    </div>
  );
}

/** How far the copying is, over all the files. */
function Copying({ files, at, onCancel }: { files: File[]; at: { file: number; share: number }; onCancel: () => void }) {
  const file = files[at.file];
  const size = (some: File[]) => some.reduce((sum, f) => sum + f.size, 0);
  const share = (size(files.slice(0, at.file)) + at.share * file.size) / size(files);
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-3 text-xs">
        <span className="truncate">
          Copying {file.name} ({fileSize(file.size)}
          {files.length > 1 && `, file ${at.file + 1} of ${files.length}`}) to AgroTwin… {Math.floor(share * 100)}%
        </span>
        <button
          type="button"
          onClick={onCancel}
          className="flex shrink-0 items-center gap-1 text-muted-foreground hover:text-foreground"
        >
          <X size={13} /> Cancel
        </button>
      </div>
      <div
        role="progressbar"
        aria-label="Copied"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.floor(share * 100)}
        className="h-1.5 overflow-hidden rounded-full bg-muted"
      >
        <div className="h-full rounded-full bg-brand transition-[width] duration-500" style={{ width: `${share * 100}%` }} />
      </div>
      <p className="text-xs text-muted-foreground">Keep this page open until it is done.</p>
    </div>
  );
}
