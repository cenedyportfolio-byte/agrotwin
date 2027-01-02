"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, GraduationCap, Loader2, SquarePen, Trash2 } from "lucide-react";
import { cn } from "cn";
import { api } from "@/lib/api";
import { fileSize } from "@/lib/bytes";
import { serverTime } from "@/lib/serverTime";
import type { LearnedModel, TrainingProject, TrainingShown } from "@/lib/types";
import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { LEARNED } from "./annotate/useFind";
import { JobPanel, useTrainingJob } from "./JobPanel";
import { NeedsModel, useModelFiles } from "./ModelFiles";
import { many } from "./states";
import { SELECT } from "./styles";
import { imagesHref, useImages } from "./useImages";

const ROUNDS = [
  { rounds: 50, label: "Short: 50 rounds, to try it out" },
  { rounds: 100, label: "Normal: 100 rounds" },
  { rounds: 200, label: "Long: 200 rounds" },
];
const USEFUL = 20; // finished images from which on a model starts to help
const keyOf = (p: TrainingProject) => `${p.where} ${p.source_id} ${p.group}`;
const kindOf = (s: TrainingShown) => `${s.layer === "" ? "RGB" : s.layer} ${s.method ?? ""} ${s.scale}`;

/** Trains a model on the finished images, and shows the ones that were trained. */
export function Learn() {
  const qc = useQueryClient();
  const { list, images } = useImages();
  const learned = useQuery({ queryKey: LEARNED, queryFn: api.listLearnedModels });
  const jobKey = ["training-learn-job"];
  const { job, busy } = useTrainingJob(jobKey, api.getLearnJob, () => qc.invalidateQueries({ queryKey: LEARNED }));
  if (list.isError) return <p className="text-sm text-problem">{list.error.message}</p>;
  if (!list.data || !learned.data) return <Loader2 className="animate-spin text-muted-foreground" size={18} />;
  return (
    <div className="max-w-4xl space-y-5">
      <p className="text-sm text-muted-foreground">
        The best way to label many images: label some by hand, train a model on them, let it label the rest, correct that, and
        train again. Each round it knows your weeds better. All of it happens on this computer.
      </p>
      <TrainForm
        key={learned.data.length} // the next one gets another name
        projects={list.data}
        models={learned.data}
        busy={busy}
        onStarted={(queued) => qc.setQueryData(jobKey, queued)}
      />
      <JobPanel job={job} title="Training the model" />
      <section className="space-y-3">
        <h2 className="text-sm font-semibold">Your models</h2>
        {learned.data.length === 0 && <p className="text-sm text-muted-foreground">None yet.</p>}
        {learned.data.map((model) => (
          <Model key={model.name} model={model} images={images} />
        ))}
        {learned.data.length > 0 && (
          <p className="text-xs text-muted-foreground">
            They are used only where you choose them, on the page Annotate: the crop health of your flights does not change.
            They are made with Ultralytics YOLO (licence AGPL-3.0: free for research; who sells a program with such a model
            must publish its code, or buy a licence).
          </p>
        )}
      </section>
    </div>
  );
}

function TrainForm({
  projects,
  models,
  busy,
  onStarted,
}: {
  projects: TrainingProject[];
  models: LearnedModel[];
  busy: boolean;
  onStarted: (job: Awaited<ReturnType<typeof api.learnModel>>) => void;
}) {
  const ready = projects.filter((p) => p.counts.done > 0);
  const [without, setWithout] = useState<string[]>([]);
  const [name, setName] = useState(() => freeName(models));
  const [asked, setAsked] = useState<string | null>(null);
  const [rounds, setRounds] = useState(100);
  const { ready: there } = useModelFiles();
  const chosen = ready.filter((p) => !without.includes(keyOf(p)));
  // the kinds of images that all of them have
  const kinds = (chosen[0]?.shown ?? []).filter((s) => chosen.every((p) => p.shown.some((o) => kindOf(o) === kindOf(s))));
  const kind = kinds.find((s) => kindOf(s) === asked) ?? kinds[0];
  const start = useMutation({
    mutationFn: () =>
      api.learnModel({
        name,
        projects: chosen.map(({ where, source_id, group }) => ({ where, source_id, group })),
        layer: kind?.layer || "RGB",
        method: kind?.method ?? null,
        scale: kind?.scale ?? 1,
        rounds,
      }),
    onSuccess: onStarted,
  });
  const done = chosen.reduce((sum, p) => sum + p.counts.done, 0);
  const shapes = chosen.reduce((sum, p) => sum + p.shapes, 0);
  return (
    <section className="space-y-4 rounded-xl border border-border bg-surface p-4 sm:p-5">
      <h2 className="text-sm font-semibold">Train a new model</h2>
      {ready.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No image is done yet.{" "}
          <Link href="/training/annotate" className="font-medium text-brand underline-offset-4 hover:underline">
            Label some images
          </Link>{" "}
          and mark them as done first: about {USEFUL} with weeds in them, and some without.
        </p>
      ) : (
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            start.mutate();
          }}
        >
          <fieldset className="space-y-2 text-sm">
            <legend className="mb-1.5 font-medium">It learns from the finished images of</legend>
            {ready.map((p) => (
              <label key={keyOf(p)} className="flex cursor-pointer items-start gap-2">
                <Checkbox
                  className="mt-0.5"
                  checked={!without.includes(keyOf(p))}
                  onCheckedChange={(on) => setWithout(on ? without.filter((k) => k !== keyOf(p)) : [...without, keyOf(p)])}
                />
                <span>
                  {p.source_name === p.group ? p.group : `${p.source_name} · ${p.group}`}{" "}
                  <span className="text-muted-foreground">
                    ({many(p.counts.done, "finished image")}, {many(p.shapes, "label")})
                  </span>
                </span>
              </label>
            ))}
          </fieldset>
          <div className="grid gap-4 sm:grid-cols-3">
            <label className="space-y-1.5 text-sm">
              <span className="block font-medium">Name</span>
              <Input value={name} maxLength={40} required onChange={(e) => setName(e.target.value)} className="h-9" />
            </label>
            <label className="space-y-1.5 text-sm">
              <span className="block font-medium">Images it looks at</span>
              <select
                value={kind ? kindOf(kind) : ""}
                onChange={(e) => setAsked(e.target.value)}
                disabled={!kind}
                className={cn(SELECT, "w-full")}
              >
                {kinds.map((s) => (
                  <option key={kindOf(s)} value={kindOf(s)}>
                    {s.title}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1.5 text-sm">
              <span className="block font-medium">How long</span>
              <select value={rounds} onChange={(e) => setRounds(Number(e.target.value))} className={cn(SELECT, "w-full")}>
                {ROUNDS.map((r) => (
                  <option key={r.rounds} value={r.rounds}>
                    {r.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <NeedsModel id="yolo">A new model starts from one that can see already. Its file is not on this computer yet.</NeedsModel>
          <div className="flex flex-wrap items-center gap-3">
            <Button size="lg" type="submit" disabled={busy || start.isPending || !kind || !there("yolo")}>
              {busy || start.isPending ? <Loader2 className="animate-spin" /> : <GraduationCap />} Train
            </Button>
            <p className="min-w-0 flex-1 basis-64 text-sm text-muted-foreground">
              {!chosen.length
                ? "Tick at least one of them."
                : !kind
                  ? "These have no kind of images in common. Untick some."
                  : done < USEFUL
                    ? `Only ${many(done, "image")} with ${many(shapes, "label")}: enough to try it out. It becomes useful with about ${USEFUL} images with weeds.`
                    : `${many(done, "image")} with ${many(shapes, "label")}. A fifth of them is kept back to test the model on.`}
            </p>
          </div>
          {start.error && <p className="text-sm text-problem">{start.error.message}</p>}
        </form>
      )}
    </section>
  );
}

/** "weeds 3", when there are "weeds 1" and "weeds 2". */
function freeName(models: LearnedModel[]): string {
  const taken = new Set(models.map((m) => m.name.toLowerCase()));
  for (let n = 1; ; n++) if (!taken.has(`weeds ${n}`)) return `weeds ${n}`;
}

const WEAK = 0.2; // a model that finds less than this share
const FEW = 20; // labels in the test: with fewer, one weed more or less changes the numbers a lot

function Model({ model, images }: { model: LearnedModel; images: TrainingProject | null }) {
  const qc = useQueryClient();
  const remove = useMutation({
    mutationFn: () => api.deleteLearnedModel(model.name),
    onSettled: () => qc.invalidateQueries({ queryKey: LEARNED }),
  });
  const { result } = model;
  const of100 = (share: number) => Math.round(share * 100);
  const sources = model.sources.map((s) => (s.title && s.title !== s.group ? `${s.title} · ${s.group}` : s.group)).join(", ");
  return (
    <div className="space-y-3 rounded-xl border border-border bg-surface p-4">
      <div>
        <h3 className="font-medium">
          {model.name} <span className="font-normal text-muted-foreground">· finds {model.classes.join(", ")}</span>
        </h3>
        <p className="text-xs text-muted-foreground">
          {serverTime(model.made_at)?.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })} · {result.rounds} rounds,{" "}
          {Math.max(1, Math.round(model.seconds / 60))} min · learned from {many(model.images.train, "image")} with{" "}
          {many(model.shapes.train, "label")} ({model.pictures.title}) of {sources}
        </p>
      </div>
      <dl className="grid gap-2 text-sm sm:grid-cols-2">
        <div className="rounded-lg bg-surface-2 p-3">
          <dt className="text-muted-foreground">Of 100 weeds it finds</dt>
          <dd className="text-lg font-semibold tabular-nums">{of100(result.recall)}</dd>
        </div>
        <div className="rounded-lg bg-surface-2 p-3">
          <dt className="text-muted-foreground">Of 100 plants it marks, this many are weeds</dt>
          <dd className="text-lg font-semibold tabular-nums">{of100(result.precision)}</dd>
        </div>
      </dl>
      <p className={cn("text-sm", result.recall < WEAK || !model.own_test ? "text-attention" : "text-muted-foreground")}>
        {model.own_test
          ? `Tested on ${many(model.images.test, "image")} with ${many(model.shapes.test, "label")} that it had not seen before (mAP50 ${result.map50.toFixed(2)}).`
          : "There were too few images to keep some for a test. These numbers are from the images it learned from, so they say little."}
        {model.own_test && model.shapes.test < FEW && " That is a small test, so the numbers can be far off."}
        {result.recall < WEAK && " It finds too little to be of use yet: label more images with weeds, then train again."}
      </p>
      <div className="flex flex-wrap gap-2">
        {images && (
          <Link href={imagesHref("/training/annotate", images, { model: model.name })} className={cn(buttonVariants({ size: "sm" }))}>
            <SquarePen /> Label images with it
          </Link>
        )}
        <a
          href={api.learnedModelUrl(model.name)}
          download
          title="The file for Ultralytics YOLO on another computer"
          className={cn(buttonVariants({ variant: "outline", size: "sm" }))}
        >
          <Download /> Download .pt ({fileSize(model.size_bytes)})
        </a>
        <Button
          variant="outline"
          size="sm"
          disabled={remove.isPending}
          onClick={() => window.confirm(`Delete the model ${model.name}? The labels stay.`) && remove.mutate()}
        >
          {remove.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />} Delete
        </Button>
      </div>
      {remove.error && <p className="text-sm text-problem">{remove.error.message}</p>}
    </div>
  );
}
