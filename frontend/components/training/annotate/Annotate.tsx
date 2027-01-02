"use client";

import { useRef } from "react";
import { useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCheck, Loader2, ScanSearch, SquarePen, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import type { LabelsOverview, TrainingImagesId, TrainingJob } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { JobPanel, useTrainingJob } from "../JobPanel";
import { NeedsModel } from "../ModelFiles";
import { PhotoMap } from "../PhotoMap";
import { many, STATE_ORDER, STATES } from "../states";
import { imagesHref, PROJECTS } from "../useImages";
import { ClassList } from "./ClassList";
import { Editor } from "./Editor";
import { FindHow } from "./FindHow";
import { LabelFiles } from "./LabelFiles";
import { useFind } from "./useFind";

const PAGE = "/training/annotate";

/** Labelling the cut images: how far it is, on the map of the field, the help of
 * the AI, the files, and the editor for one image (`&image=` in the address). */
export function Annotate({ images }: { images: TrainingImagesId }) {
  const qc = useQueryClient();
  const params = useSearchParams();
  const key = [images.where, images.source_id, images.group];
  const again = () => {
    for (const name of ["training-labels", "training-labels-map"]) qc.invalidateQueries({ queryKey: [name, ...key] });
    qc.invalidateQueries({ queryKey: PROJECTS });
  };
  const jobKey = ["training-images-job", "label", ...key];
  const { job, busy } = useTrainingJob(jobKey, () => api.getImagesJob(images, "label"), again);
  const refetchInterval = busy ? 4000 : false; // the squares fill while the AI goes through the images
  const overview = useQuery({ queryKey: ["training-labels", ...key], queryFn: () => api.getLabelsOverview(images), refetchInterval });
  const labels = useQuery({ queryKey: ["training-labels-map", ...key], queryFn: () => api.getLabelsOnMap(images), refetchInterval });
  const maps = useQuery({ queryKey: ["training-maps", ...key], queryFn: () => api.listTrainingMaps(images) });
  const find = useFind(overview.data?.classes, params.get("model"));

  // the editor is open while the address names an image: going back closes it
  const openedHere = useRef(false);
  const name = params.get("image");
  const open = (next: string) => {
    window.history.pushState(null, "", imagesHref(PAGE, images, { image: next }));
    openedHere.current = true;
  };
  const close = () => {
    if (openedHere.current) window.history.back();
    else window.history.replaceState(null, "", imagesHref(PAGE, images));
    openedHere.current = false;
    again();
  };

  if (overview.isError) return <p className="text-sm text-problem">{overview.error.message}</p>;
  if (!overview.data) return <Loader2 className="animate-spin text-muted-foreground" size={18} />;
  const now = overview.data;
  return (
    <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_21rem]">
      <div className="min-w-0 space-y-2">
        {maps.isPending ? (
          <div className="flex h-[50dvh] min-h-72 items-center justify-center sm:h-[65dvh] rounded-xl border border-border bg-surface">
            <Loader2 className="animate-spin text-muted-foreground" />
          </div>
        ) : (
          <PhotoMap
            images={images}
            map={maps.data?.[0] ?? null}
            size={now.size}
            squares={now.images}
            labels={labels.data}
            onOpen={(image) => open(image.name)}
            className="h-[50dvh] min-h-72 sm:h-[65dvh]" // on a phone there must be room beside it to scroll the page
          />
        )}
        <p className="text-xs text-muted-foreground">
          Each square is one image: click on it to label it. Turn the wheel, or use two fingers, to zoom.
        </p>
      </div>
      <div className="min-w-0 space-y-4">
        <Progress overview={now} onOpen={open} />
        <section className="space-y-2 rounded-xl border border-border bg-surface p-4">
          <h2 className="text-sm font-semibold">Classes</h2>
          <ClassList images={images} classes={now.classes} onChanged={again} />
        </section>
        <AiHelp images={images} overview={now} find={find} job={job} busy={busy} jobKey={jobKey} onChanged={again} />
        <LabelFiles images={images} overview={now} onChanged={again} />
      </div>
      {name && now.images.some((i) => i.name === name) && (
        <Editor
          images={images}
          overview={now}
          name={name}
          find={find}
          onOpen={(next) => window.history.replaceState(null, "", imagesHref(PAGE, images, { image: next }))}
          onClose={close}
        />
      )}
    </div>
  );
}

function Progress({ overview, onOpen }: { overview: LabelsOverview; onOpen: (name: string) => void }) {
  const { counts, images } = overview;
  const total = images.length;
  const first = (["check", "started", "open", "done"] as const).map((s) => images.find((i) => i.state === s)).find(Boolean);
  const todo = counts.check
    ? `Check what the AI found (${counts.check.toLocaleString()})`
    : counts.done === total
      ? "Look through the images"
      : counts.done || counts.started
        ? "Go on labelling"
        : "Start labelling";
  return (
    <section className="space-y-3 rounded-xl border border-border bg-surface p-4">
      <h2 className="text-sm font-semibold">
        {counts.done.toLocaleString()} of {total.toLocaleString()} images done
      </h2>
      <div className="flex h-2 overflow-hidden rounded-full bg-muted" aria-hidden>
        {STATE_ORDER.filter((s) => s !== "open").map((s) => (
          <span key={s} style={{ width: `${(counts[s] / total) * 100}%`, background: STATES[s].color }} />
        ))}
      </div>
      <ul className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
        {STATE_ORDER.map((s) => (
          <li key={s} className="flex items-center gap-1.5" title={STATES[s].hint}>
            <span className="size-2.5 rounded-sm" style={{ background: STATES[s].color }} />
            <span className="text-muted-foreground">{STATES[s].label}</span>
            <span className="ml-auto tabular-nums">{counts[s].toLocaleString()}</span>
          </li>
        ))}
      </ul>
      {first && (
        <Button size="lg" className="w-full" onClick={() => onOpen(first.name)}>
          <SquarePen /> {todo}
        </Button>
      )}
    </section>
  );
}

/** Lets the AI go through all images that are not done. */
function AiHelp({
  images,
  overview,
  find,
  job,
  busy,
  jobKey,
  onChanged,
}: {
  images: TrainingImagesId;
  overview: LabelsOverview;
  find: ReturnType<typeof useFind>;
  job: TrainingJob | null;
  busy: boolean;
  jobKey: string[];
  onChanged: () => void;
}) {
  const qc = useQueryClient();
  const { counts, classes } = overview;
  const { settings } = find;
  const start = useMutation({
    mutationFn: () => api.labelAllImages(images, settings),
    onSuccess: (queued) => qc.setQueryData(jobKey, queued),
  });
  const drop = useMutation({ mutationFn: () => api.dropAiLabels(images), onSettled: onChanged });
  const finish = useMutation({ mutationFn: () => api.finishLabels(images), onSettled: onChanged });
  const examples = classes.some((c) => c.shapes > 0);
  const usable = find.usable && (settings.how !== "similar" || examples);
  const todo = overview.images.length - counts.done;
  const able = usable && !busy && !start.isPending && todo > 0;
  const { found, with_finds, images: seen } = job?.result ?? {};
  return (
    <section className="space-y-3 rounded-xl border border-border bg-surface p-4">
      <h2 className="text-sm font-semibold">Let the AI help</h2>
      <p className="text-xs text-muted-foreground">
        {settings.how === "similar"
          ? "Outline a few weeds yourself, in two or three images. The AI then looks for more of them in all the others."
          : settings.how === "typed"
            ? "Type what the AI should find. It then looks for it in all images that are not done. Try it in one image first: open one, and press S."
            : "Your model looks for what it has learned in all images that are not done."}{" "}
        Nothing it marks counts until you have checked it.
      </p>
      <FindHow find={find} classes={classes} />
      {settings.how === "typed" && find.typed.boxes && find.usable && (
        <NeedsModel id="sam">This AI marks weeds with boxes. With SAM 2.1 you get their outlines.</NeedsModel>
      )}
      <Button className="w-full" variant="outline" disabled={!able} onClick={() => start.mutate()}>
        {busy || start.isPending ? <Loader2 className="animate-spin" /> : <ScanSearch />} Look through {many(todo, "image")}
      </Button>
      {settings.how === "similar" && !examples && (
        <p className="text-xs text-muted-foreground">No weed is outlined yet: the AI doesn&apos;t know what to look for.</p>
      )}
      {start.error && <p className="text-xs text-problem">{start.error.message}</p>}
      <JobPanel job={job} title="The AI looks through the images" />
      {job?.status === "COMPLETED" && (counts.check > 0 || !Number(found)) && (
        <p className="text-xs">
          {Number(found)
            ? `The AI looked through ${many(Number(seen), "image")} and marked ${many(Number(found), "plant")} in ${with_finds} of them. Check them: their squares are orange.`
            : `The AI looked through ${many(Number(seen), "image")} and found nothing it was sure of. Move the slider to the left and try again, or ${settings.how === "typed" ? "type it in other words" : "outline a few more weeds first"}.`}
        </p>
      )}
      {(counts.check > 0 || counts.started > 0) && !busy && (
        <div className="flex flex-wrap gap-1.5">
          {counts.check > 0 && (
            <Button
              size="sm"
              variant="outline"
              disabled={drop.isPending}
              onClick={() => window.confirm("Remove everything the AI marked and nobody has checked yet? Your own labels stay.") && drop.mutate()}
            >
              {drop.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />} Remove unchecked AI labels
            </Button>
          )}
          {counts.started > 0 && (
            <Button
              size="sm"
              variant="outline"
              disabled={finish.isPending}
              title="Images with labels drawn by a person that nobody has marked as done"
              onClick={() =>
                window.confirm(
                  `Mark ${many(counts.started, "started image")} as done? Do this only when every weed in them is labelled: the AI learns that the rest is not a weed.`,
                ) && finish.mutate()
              }
            >
              {finish.isPending ? <Loader2 className="animate-spin" /> : <CheckCheck />} Mark the started ones as done
            </Button>
          )}
        </div>
      )}
      {(drop.error ?? finish.error) && <p className="text-xs text-problem">{(drop.error ?? finish.error)?.message}</p>}
    </section>
  );
}
