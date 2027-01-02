"use client";

import { useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { ChevronDown, FileArchive, FileUp, Loader2 } from "lucide-react";
import { cn } from "cn";
import { api } from "@/lib/api";
import type { LabelsOverview, TrainingImagesId } from "@/lib/types";
import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { many } from "../states";
import { SELECT } from "../styles";

function More({ title, open, children }: { title: string; open?: boolean; children: React.ReactNode }) {
  return (
    <details className="group text-sm" open={open}>
      <summary className="flex w-fit cursor-pointer list-none items-center gap-1 font-medium hover:text-brand">
        <ChevronDown size={14} className="-rotate-90 transition-transform group-open:rotate-0" /> {title}
      </summary>
      <div className="mt-2 space-y-2 pl-5">{children}</div>
    </details>
  );
}

/** The labels as files: for training elsewhere, for other programs, and back from there. */
export function LabelFiles({ images, overview, onChanged }: { images: TrainingImagesId; overview: LabelsOverview; onChanged: () => void }) {
  const { shown, counts, started, folder } = overview;
  const [set, setSet] = useState(shown[0]?.name ?? "");
  const [test, setTest] = useState(20);
  const [boxes, setBoxes] = useState(false);
  const [replace, setReplace] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const bring = useMutation({ mutationFn: (files: File[]) => api.importLabels(images, files, replace), onSuccess: onChanged });
  const link = (able: boolean, variant: "default" | "outline") =>
    cn(buttonVariants({ variant, size: "sm" }), !able && "pointer-events-none opacity-50");
  const got = bring.data;
  return (
    <section className="space-y-3 rounded-xl border border-border bg-surface p-4">
      <h2 className="text-sm font-semibold">Files: YOLO, COCO, X-AnyLabeling</h2>
      <More title="Training dataset (images and labels)" open>
        <p className="text-xs text-muted-foreground">
          The finished images ({counts.done.toLocaleString()}) with their labels, as YOLO (.txt) and COCO (.json), split into
          images to train with and images to test with.
        </p>
        <label className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">Images</span>
          <select value={set} onChange={(e) => setSet(e.target.value)} className={cn(SELECT, "min-w-0 flex-1 py-1")}>
            {shown.map((s) => (
              <option key={s.name} value={s.name}>
                {s.title}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">Kept for testing</span>
          <select value={test} onChange={(e) => setTest(Number(e.target.value))} className={cn(SELECT, "py-1")}>
            {[0, 10, 20, 30].map((v) => (
              <option key={v} value={v}>
                {v ? `${v}%` : "none"}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">YOLO labels</span>
          <select value={boxes ? "boxes" : "polygons"} onChange={(e) => setBoxes(e.target.value === "boxes")} className={cn(SELECT, "py-1")}>
            <option value="polygons">Polygons (segmentation)</option>
            <option value="boxes">Boxes (detection)</option>
          </select>
        </label>
        <a href={api.datasetZipUrl(images, set, test, boxes)} download aria-disabled={!counts.done} className={link(counts.done > 0, "default")}>
          <FileArchive /> Download the dataset
        </a>
        {counts.done === 0 && <p className="text-xs text-muted-foreground">No image is done yet.</p>}
      </More>
      <More title="Only the labels">
        <p className="text-xs text-muted-foreground">
          One .json for each image (X-AnyLabeling, LabelMe), one .txt (YOLO), and one coco.json for all. They fit the images
          of every map and band, the enhanced ones too.
        </p>
        <a href={api.labelsZipUrl(images)} download aria-disabled={!started} className={link(started, "outline")}>
          <FileArchive /> Download the labels
        </a>
        <p className="text-[11px] break-all text-muted-foreground">
          Folder: {folder}
          <br />
          In X-AnyLabeling: open the folder of the RGB images, then File → Change Output Dir → the folder “json” in it.
        </p>
      </More>
      <More title="Bring in labels from another program">
        <p className="text-xs text-muted-foreground">
          X-AnyLabeling or LabelMe (.json), YOLO (.txt with their classes.txt), COCO (.json), or a ZIP of these. The files need
          the names of the images.
        </p>
        <label className="flex cursor-pointer items-center gap-2 text-xs">
          <Checkbox checked={replace} onCheckedChange={(on) => setReplace(on === true)} /> Also for images that have labels here:
          replace them
        </label>
        <input
          ref={input}
          type="file"
          multiple
          accept=".json,.txt,.zip"
          className="hidden"
          aria-label="Label files"
          onChange={(e) => {
            const files = [...(e.target.files ?? [])];
            e.target.value = ""; // the same files can be chosen again
            if (files.length) bring.mutate(files);
          }}
        />
        <Button variant="outline" size="sm" disabled={bring.isPending} onClick={() => input.current?.click()}>
          {bring.isPending ? <Loader2 className="animate-spin" /> : <FileUp />} Choose files
        </Button>
        {bring.error && <p className="text-xs text-problem">{bring.error.message}</p>}
        {got && (
          <p className="text-xs">
            {many(got.shapes, "label")} for {many(got.images, "image")}.
            {got.kept > 0 && ` ${many(got.kept, "image")} had labels here already: these were kept.`}
            {got.unknown > 0 && ` Left out, as they belong to other images: ${many(got.unknown, "file")}.`}
          </p>
        )}
      </More>
    </section>
  );
}
