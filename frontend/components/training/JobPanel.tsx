"use client";

import { useEffect, useRef } from "react";
import { useMutation, useQuery, type QueryKey } from "@tanstack/react-query";
import { Loader2, Square } from "lucide-react";
import { api, isJobActive } from "@/lib/api";
import type { TrainingJob } from "@/lib/types";
import { ProcessingProgress } from "@/components/surveys/ProcessingProgress";
import { Button } from "@/components/ui/button";

/** The latest job of a kind, asked again while it runs. `onEnd`: it has just finished, or was stopped. */
export function useTrainingJob(queryKey: QueryKey, load: () => Promise<TrainingJob | null>, onEnd: () => void) {
  const { data: job } = useQuery({
    queryKey,
    queryFn: load,
    refetchInterval: (q) => (isJobActive(q.state.data) ? 1000 : false),
  });
  const busy = isJobActive(job);
  const was = useRef(busy);
  useEffect(() => {
    if (was.current && !busy) onEnd();
    was.current = busy;
  }, [busy, onEnd]);
  return { job: job ?? null, busy };
}

/** A job under way, or why it failed. */
export function JobPanel({ job, title }: { job: TrainingJob | null; title: string }) {
  const stop = useMutation({ mutationFn: (id: string) => api.stopTrainingJob(id) });
  if (!job || job.status === "COMPLETED") return null;
  const asked = stop.variables === job.id; // and not the job before this one
  const stopping = asked && (stop.isPending || stop.isSuccess);
  return (
    <div className="space-y-2">
      <ProcessingProgress job={job} title={title} />
      {job.status === "QUEUED" && <p className="text-xs text-muted-foreground">It starts when the work before it is done.</p>}
      {isJobActive(job) && (
        <Button
          variant="outline"
          size="sm"
          disabled={stopping}
          onClick={() => window.confirm("Stop it? What it has made so far may be lost.") && stop.mutate(job.id)}
        >
          {stopping ? <Loader2 className="animate-spin" /> : <Square />} Stop
        </Button>
      )}
      {asked && stop.error && <p className="text-xs text-problem">{stop.error.message}</p>}
    </div>
  );
}
