import { useEffect, useState } from "react";
import { Check, Loader2, Circle, X, Clock } from "lucide-react";
import type { ProcessingJob, ProcessingStep } from "@/lib/types";
import { isJobActive } from "@/lib/api";
import { useMe } from "@/lib/useMe";
import { queueText } from "@/lib/queue";
import { serverTime } from "@/lib/serverTime";

const STATUS_LABEL: Record<string, string> = {
  PENDING: "Waiting for photos",
  UPLOADING: "Receiving photos",
  QUEUED: "Waiting in line",
  PROCESSING: "Working",
  GENERATING_ORTHOMOSAIC: "Building the field map",
  GENERATING_ANALYSIS: "Checking crop health",
  COMPLETED: "Done",
  FAILED: "Failed",
};

/** "45 s", "3 min 12 s", "24 min", "2 h 05 min". */
function span(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 10) return `${m} min ${s % 60} s`;
  if (m < 60) return `${m} min`;
  return `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min`;
}

/** Seconds from a server time to another one (or to `now`, in ms). */
function secondsFrom(from: string | null | undefined, to: string | null | undefined | number): number | null {
  const a = serverTime(from);
  const b = typeof to === "number" ? to : serverTime(to)?.getTime();
  return a && b != null ? (b - a.getTime()) / 1000 : null;
}

/** The time now, ticking every second while `ticking` (the elapsed times count up). */
function useNow(ticking: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!ticking) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [ticking]);
  return now;
}

function StepRow({
  step,
  isCurrent,
  working,
  now,
  fraction,
  detail,
}: {
  step: ProcessingStep;
  isCurrent: boolean;
  working: boolean;
  now: number;
  fraction: number | null;
  detail: string | null;
}) {
  const icon =
    step.status === "complete" ? (
      <Check size={16} className="text-healthy" />
    ) : step.status === "failed" ? (
      <X size={16} className="text-problem" />
    ) : isCurrent && working ? (
      <Loader2 size={16} className="animate-spin text-attention" />
    ) : isCurrent ? (
      <Clock size={15} className="text-muted-foreground" />
    ) : (
      <Circle size={14} className="text-muted-foreground" />
    );
  // how long it took, or (the step under way) how long it has been going
  const took =
    step.status === "complete" ? secondsFrom(step.started_at, step.done_at) : isCurrent && working ? secondsFrom(step.started_at, now) : null;
  const line = isCurrent ? (detail ?? step.note ?? null) : null;

  return (
    <div className="py-1.5 text-sm">
      <div className="flex items-center gap-3">
        {icon}
        <span className={`flex-1 ${step.status === "pending" && !isCurrent ? "text-muted-foreground" : ""} ${isCurrent && working ? "font-medium" : ""}`}>
          {step.label}
        </span>
        {took != null && took >= 1 && <span className="shrink-0 text-xs tabular-nums text-muted-foreground">{span(took)}</span>}
      </div>
      {isCurrent && (line || (working && fraction != null)) && (
        <div className="ml-7 mt-1 space-y-1.5">
          {line && <div className="text-xs text-muted-foreground">{line.replace(" - ", " · ")}</div>}
          {working && fraction != null && (
            <div className="h-1 overflow-hidden rounded-full bg-muted">
              <div className="h-full rounded-full bg-attention transition-[width] duration-700 ease-out" style={{ width: `${fraction * 100}%` }} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** The big number and bar: how much is done and left, and about how long to go. */
function Overall({ job, working, now }: { job: ProcessingJob; working: boolean; now: number }) {
  const done = job.status === "COMPLETED";
  const failed = job.status === "FAILED";
  const pct = done ? 100 : (job.progress?.percent ?? 0);
  const elapsed = secondsFrom(job.started_at, done || failed ? job.finished_at : now);
  // from the pace so far; only once there is a pace to go by
  const left = working && pct >= 3 && pct < 100 && elapsed != null && elapsed >= 15 ? (elapsed * (100 - pct)) / pct : null;

  return (
    <div className="mb-4">
      <div className="flex items-end justify-between gap-3">
        {failed ? (
          // a percentage would only count the steps that finished before it stopped
          <span className="text-2xl font-semibold leading-none text-problem">Stopped</span>
        ) : (
          <div className="flex items-baseline gap-2">
            <span className="text-3xl font-semibold leading-none tabular-nums">
              {Math.floor(pct)}
              <span className="text-lg">%</span>
            </span>
            <span className="text-xs text-muted-foreground">{done ? "done" : `done · ${Math.ceil(100 - pct)}% left`}</span>
          </div>
        )}
        <div className="text-right text-xs tabular-nums text-muted-foreground">
          {left != null && <div className="font-medium text-foreground">about {span(left)} left</div>}
          {elapsed != null && elapsed >= 1 && (
            <div>{done ? `took ${span(elapsed)}` : failed ? `ran ${span(elapsed)}` : `${span(elapsed)} so far`}</div>
          )}
        </div>
      </div>
      <div
        className="relative mt-3 h-2.5 overflow-hidden rounded-full bg-muted"
        role="progressbar"
        aria-label="Work done"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.floor(pct)}
      >
        <div
          className={`h-full rounded-full transition-[width] duration-700 ease-out ${failed ? "bg-problem" : done ? "bg-healthy" : "bg-brand"}`}
          style={{ width: `${Math.max(pct, 2)}%` }}
        />
        {working && <div className="absolute inset-y-0 left-0 animate-pulse rounded-full bg-white/30" style={{ width: `${pct}%` }} />}
      </div>
    </div>
  );
}

export function ProcessingProgress({
  job,
  title = "Creating Digital Twin",
  action,
}: {
  job: ProcessingJob;
  title?: string;
  /** Rendered under a failed job (typically a retry button). */
  action?: React.ReactNode;
}) {
  const running = isJobActive(job);
  const working = running && job.status !== "QUEUED"; // the worker has it
  const now = useNow(working);
  // the bar once the worker has started: not while photos arrive or it waits in line
  const showOverall = !!job.started_at && !["PENDING", "UPLOADING", "QUEUED"].includes(job.status);
  return (
    <div className="rounded-xl border border-border bg-surface p-5">
      <div className="flex items-center justify-between mb-3">
        <h3 className="font-semibold text-sm">{title}</h3>
        <span
          className={`text-xs font-medium ${
            job.status === "FAILED" ? "text-problem" : job.status === "COMPLETED" ? "text-healthy" : "text-muted-foreground"
          }`}
        >
          {STATUS_LABEL[job.status] ?? job.status}
        </span>
      </div>
      {job.status === "QUEUED" && job.queue && <p className="-mt-1 mb-2 text-xs text-muted-foreground">{queueText(job.queue)}</p>}
      {showOverall && <Overall job={job} working={working} now={now} />}
      <div>
        {job.steps.map((step) => (
          <StepRow
            key={step.key}
            step={step}
            isCurrent={job.current_step === step.key}
            working={working}
            now={now}
            fraction={job.progress?.step_fraction ?? null}
            detail={job.progress?.detail ?? null}
          />
        ))}
      </div>
      {job.status === "FAILED" && (
        <div className="mt-3 space-y-2 border-t border-border pt-3">
          <div className="text-xs text-problem break-words">{job.error_message ?? "Processing failed."}</div>
          <StaffDetail detail={job.error_detail} />
          {action}
        </div>
      )}
    </div>
  );
}

function StaffDetail({ detail }: { detail: string | null | undefined }) {
  const { isStaff } = useMe();
  if (!isStaff || !detail) return null;
  return <div className="font-mono text-[11px] text-muted-foreground break-words">Staff detail: {detail}</div>;
}
