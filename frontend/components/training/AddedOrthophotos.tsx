"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { cn } from "cn";
import { Loader2, Trash2, UploadCloud, X } from "lucide-react";
import { api } from "@/lib/api";
import { fileSize } from "@/lib/bytes";
import type { TrainingOrthophoto } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { SELECT } from "./styles";

/** The orthophotos added from somebody's disk: choose one, add one, delete one. */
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
  const cancel = useRef<AbortController | null>(null);
  const [share, setShare] = useState(0);
  useEffect(() => () => cancel.current?.abort(), []); // the page is left: nobody waits for it any more

  const add = useMutation({
    mutationFn: (file: File) => {
      cancel.current = new AbortController();
      setShare(0);
      return api.addTrainingOrthophoto(file, setShare, cancel.current.signal);
    },
    onSuccess: async (added) => {
      await qc.invalidateQueries({ queryKey: ["training-orthophotos"] });
      onChoose(added.id);
    },
  });
  const remove = useMutation({
    mutationFn: (gone: string) => api.deleteTrainingOrthophoto(gone),
    onSuccess: () => {
      onChoose(null);
      qc.invalidateQueries({ queryKey: ["training-orthophotos"] });
    },
  });

  const cancelled = add.isError && add.error.name === "AbortError";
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
                if (id && window.confirm(`Delete "${id}" from AgroTwin, with all the images cut from it? The file on your disk stays.`))
                  remove.mutate(id);
              }}
            >
              {remove.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />} Delete
            </Button>
          </>
        )}
        <Button size="lg" disabled={add.isPending} onClick={() => input.current?.click()}>
          <UploadCloud /> Add an orthophoto
        </Button>
        <input
          ref={input}
          type="file"
          accept=".tif,.tiff"
          aria-label="Orthophoto file"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = ""; // the same file can be chosen again
            if (file) add.mutate(file);
          }}
        />
      </div>
      {add.isPending && (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-3 text-xs">
            <span className="truncate">
              Copying {add.variables.name} ({fileSize(add.variables.size)}) to AgroTwin… {Math.floor(share * 100)}%
            </span>
            <button
              type="button"
              onClick={() => cancel.current?.abort()}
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
      )}
      {add.isError && !cancelled && <p className="text-sm text-problem">{add.error.message}</p>}
      {remove.isError && <p className="text-sm text-problem">{remove.error.message}</p>}
      {!add.isPending && (
        <p className="text-xs text-muted-foreground">
          A TIFF from OpenDroneMap, WebODM, Metashape, Pix4D or DJI Terra (.tif), of any size. AgroTwin makes its own
          copy; the file on your disk stays as it is.
        </p>
      )}
    </div>
  );
}
