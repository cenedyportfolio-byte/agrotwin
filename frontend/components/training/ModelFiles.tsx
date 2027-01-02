"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Download, ExternalLink, Loader2, Trash2, TriangleAlert, X } from "lucide-react";
import { cn } from "cn";
import { api } from "@/lib/api";
import { fileSize } from "@/lib/bytes";
import type { TrainingModelFile } from "@/lib/types";
import { Button, buttonVariants } from "@/components/ui/button";

const MODELS = ["training-models"];

/** The AI models Training OP can use, asked again while one is being downloaded. */
export function useModelFiles() {
  const { data, error } = useQuery({
    queryKey: MODELS,
    queryFn: api.listTrainingModels,
    refetchInterval: (q) => (q.state.data?.some((m) => m.state === "downloading") ? 700 : false),
    refetchOnWindowFocus: "always", // somebody may have started Ollama meanwhile, or put SAM 3 into its folder
  });
  const find = (id: TrainingModelFile["id"]) => data?.find((m) => m.id === id);
  return { models: data, error, find, ready: (id: TrainingModelFile["id"]) => find(id)?.state === "ready" && !find(id)?.problem };
}

/** Fetches a model's file, shows how far that is, or why it can't be used. */
export function ModelButton({ model, size = "sm" }: { model: TrainingModelFile; size?: "sm" | "xs" }) {
  const qc = useQueryClient();
  const again = () => qc.invalidateQueries({ queryKey: MODELS });
  const download = useMutation({
    mutationFn: () => api.downloadTrainingModel(model.id),
    onSuccess: (now) => qc.setQueryData(MODELS, now),
  });
  const cancel = useMutation({ mutationFn: () => api.cancelTrainingModel(model.id), onSettled: again });
  const share = Math.min(1, model.received_bytes / model.size_bytes);
  const failed = model.error ?? download.error?.message;
  if (model.problem) return <GetProgram model={model} size={size} />;
  if (model.steps.length || (model.state === "ready" && !failed)) return null;
  return (
    <div className="space-y-1">
      {model.state === "downloading" ? (
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <div className="h-1.5 w-28 overflow-hidden rounded-full bg-muted">
            <div className="h-full rounded-full bg-brand transition-[width]" style={{ width: `${share * 100}%` }} />
          </div>
          <span className="tabular-nums">
            {fileSize(model.received_bytes)} of {fileSize(model.size_bytes)}
          </span>
          <Button variant="ghost" size="icon-xs" aria-label={`Stop downloading ${model.name}`} onClick={() => cancel.mutate()}>
            <X />
          </Button>
        </div>
      ) : (
        model.state !== "ready" && (
          <Button size={size} variant="outline" disabled={download.isPending} onClick={() => download.mutate()}>
            {download.isPending ? <Loader2 className="animate-spin" /> : <Download />} Download {model.name} (
            {fileSize(model.size_bytes)})
          </Button>
        )
      )}
      {failed && <p className="text-xs text-problem">{failed}</p>}
    </div>
  );
}

/** The way to the program a model runs in, when that is what is missing. */
function GetProgram({ model, size }: { model: TrainingModelFile; size: "sm" | "xs" }) {
  return (
    model.get && (
      <a href={model.get} target="_blank" rel="noreferrer" className={cn(buttonVariants({ variant: "outline", size }))}>
        <ExternalLink /> Get Ollama
      </a>
    )
  );
}

/** Where a model is needed and isn't there: says so, with the button to fetch it. */
export function NeedsModel({
  id,
  children,
  className,
}: {
  id: TrainingModelFile["id"];
  /** What it is needed for. */
  children: React.ReactNode;
  className?: string;
}) {
  const { find } = useModelFiles();
  const model = find(id);
  if (!model || (model.state === "ready" && !model.problem)) return null;
  return (
    <div className={cn("space-y-2 rounded-lg border border-border bg-surface-2 p-3 text-sm", className)}>
      <p className="text-muted-foreground">{model.problem ?? children}</p>
      <ModelButton model={model} />
      {!model.problem && model.steps.length > 0 && (
        <Link href="/training/models" className={cn(buttonVariants({ variant: "outline", size: "sm" }))}>
          How you get {model.name}
        </Link>
      )}
    </div>
  );
}

const USES: { use: TrainingModelFile["use"]; title: string; text: string }[] = [
  { use: "enhance", title: "Enhance images", text: "Makes the cut images larger and clearer." },
  { use: "label", title: "Help with labelling", text: "Draws outlines, and looks for more of the same weeds." },
  { use: "words", title: "Find what you type", text: "You type “find weeds”, and the AI marks them. One of these is enough." },
  { use: "train", title: "Train your own model", text: "What your model starts from before it learns your weeds." },
  { use: "program", title: "Label in another program", text: "Opens your images and labels from the page Annotate." },
];

/** All of them, by what they are for. */
export function ModelFiles() {
  const { models, error } = useModelFiles();
  if (error) return <p className="text-sm text-problem">{error.message}</p>;
  if (!models) return <Loader2 className="animate-spin text-muted-foreground" size={18} />;
  return (
    <div className="space-y-6">
      {USES.map(({ use, title, text }) => (
        <section key={use} className="space-y-2">
          <h2 className="text-sm font-semibold">
            {title} <span className="font-normal text-muted-foreground">· {text}</span>
          </h2>
          <div className="grid gap-3 lg:grid-cols-2">
            {models
              .filter((m) => m.use === use)
              .map((m) => (
                <ModelCard key={m.id} model={m} />
              ))}
          </div>
        </section>
      ))}
    </div>
  );
}

function ModelCard({ model }: { model: TrainingModelFile }) {
  const qc = useQueryClient();
  const remove = useMutation({
    mutationFn: () => api.deleteTrainingModel(model.id),
    onSettled: () => qc.invalidateQueries({ queryKey: MODELS }),
  });
  const there = model.state === "ready" || model.state === "damaged";
  const sure = model.steps.length
    ? `Delete the file of ${model.name}? You would have to get it again by hand.`
    : `Delete ${model.name} from this computer? You can download it again.`;
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-border bg-surface p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="font-medium">{model.name}</h3>
          <p className="text-xs text-muted-foreground">
            {model.size_bytes > 0 && `${fileSize(model.size_bytes)} · `}
            {model.licence}
          </p>
        </div>
        {model.state === "ready" && !model.problem && (
          <span className="flex items-center gap-1 text-xs font-medium whitespace-nowrap text-healthy">
            <CheckCircle2 size={14} /> Ready
          </span>
        )}
      </div>
      <p className="text-sm text-muted-foreground">{model.about}</p>
      {model.problem && (
        <p className="flex gap-2 text-sm text-attention">
          <TriangleAlert size={16} className="mt-0.5 shrink-0" /> {model.problem}
        </p>
      )}
      {model.state === "damaged" && (
        <p className="text-sm text-problem">The file is damaged, or another version. Delete it, then download it again.</p>
      )}
      {model.steps.length > 0 && model.state !== "ready" && (
        <ol className="list-decimal space-y-1 pl-5 text-sm">
          {model.steps.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
      )}
      {model.folder && model.state !== "ready" && <p className="text-xs break-all">Folder: {model.folder}</p>}
      <div className="mt-auto flex flex-wrap items-center gap-2">
        {model.state !== "damaged" && <ModelButton model={model} />}
        {model.steps.length > 0 && model.state !== "ready" && (
          <a href={model.url} target="_blank" rel="noreferrer" className={cn(buttonVariants({ variant: "outline", size: "sm" }))}>
            <ExternalLink /> Open the page of {model.name}
          </a>
        )}
        {there && (
          <Button
            variant="outline"
            size="sm"
            disabled={remove.isPending}
            onClick={() => window.confirm(sure) && remove.mutate()}
          >
            <Trash2 /> Delete
          </Button>
        )}
      </div>
      {remove.error && <p className="text-xs text-problem">{remove.error.message}</p>}
      {model.credit && <p className="text-[11px] text-muted-foreground">{model.credit}</p>}
      <p className="text-[11px] break-all text-muted-foreground">From {model.url}</p>
    </div>
  );
}
