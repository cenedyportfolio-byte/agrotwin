"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";

/** GB the way the server's messages and Windows count them (1024³ bytes). */
function gb(bytes: number): string {
  return (bytes / 1024 ** 3).toFixed(1);
}

interface Draft {
  ram: number;
  gpu: number;
}

/** Admins: how much of this computer's RAM and GPU memory AgroTwin may use,
 * so a big flight can't overload it (backend/app/services/limits.py). */
export function LimitsCard() {
  const qc = useQueryClient();
  const { data, error } = useQuery({
    queryKey: ["limits"],
    queryFn: api.getLimits,
    refetchInterval: 5_000, // keeps "in use now" current
  });
  // what the sliders show until Save; null = the saved values
  const [draft, setDraft] = useState<Draft | null>(null);
  const save = useMutation({
    mutationFn: (next: Draft) => api.saveLimits(next.ram, next.gpu),
    onSuccess: (res) => {
      qc.setQueryData(["limits"], res);
      setDraft(null);
    },
  });

  const ram = draft?.ram ?? data?.ram_percent ?? 0;
  const gpu = draft?.gpu ?? data?.gpu_percent ?? 0;
  const changed = !!data && !!draft && (draft.ram !== data.ram_percent || draft.gpu !== data.gpu_percent);
  const edit = (next: Draft | null) => {
    setDraft(next);
    if (!save.isIdle) save.reset();
  };

  return (
    <section className="rounded-xl border border-border bg-surface p-5 text-sm space-y-4">
      <div className="space-y-1">
        <h2 className="font-semibold text-sm">RAM and GPU limits</h2>
        <p className="text-xs text-muted-foreground">
          The most of this computer&apos;s memory AgroTwin may use, so a big flight can&apos;t overload it.
        </p>
      </div>

      {error && <p className="text-xs text-problem">{error.message}</p>}
      {!data && !error && <p className="text-xs text-muted-foreground">Reading this computer&apos;s memory…</p>}

      {data && (
        <>
          <LimitSlider
            id="limit-ram"
            label="RAM"
            percent={ram}
            lowest={data.lowest}
            highest={data.highest}
            total={data.ram_total_bytes}
            used={data.ram_used_bytes}
            warnAbove
            missing="This computer's memory can't be read here, so it isn't checked."
            onChange={(v) => edit({ ram: v, gpu })}
          >
            Quick maps and analysis pause while the computer uses more than this, and stop after 2 minutes. A
            detailed map may use what is left under the limit when it starts, and keeps that amount until it ends.
          </LimitSlider>

          <LimitSlider
            id="limit-gpu"
            label="GPU memory"
            device={data.gpu_name}
            percent={gpu}
            lowest={data.lowest}
            highest={data.highest}
            total={data.gpu_total_bytes}
            used={data.gpu_used_bytes}
            missing="No NVIDIA GPU found. The limit is used when there is one."
            onChange={(v) => edit({ ram, gpu: v })}
          >
            AgroTwin&apos;s own GPU work (quick maps, AI models) stays inside this share. The detailed map runs in
            Docker, where GPU memory can&apos;t be limited.
          </LimitSlider>

          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" disabled={!changed || save.isPending} onClick={() => draft && save.mutate(draft)}>
              {save.isPending && <Loader2 className="animate-spin" />}
              Save limits
            </Button>
            {changed && (
              <Button type="button" variant="outline" disabled={save.isPending} onClick={() => edit(null)}>
                Undo
              </Button>
            )}
            {!changed && save.isSuccess && <span className="text-xs text-healthy">Saved.</span>}
            {!changed && !save.isSuccess && !data.saved && (
              <span className="text-xs text-muted-foreground">Not saved yet: these are the server&apos;s defaults.</span>
            )}
          </div>
          {save.error && <p className="text-xs text-problem">{save.error.message}</p>}
          <p className="text-xs text-muted-foreground">
            Saved limits apply right away, except to a detailed map that is already running.
          </p>
        </>
      )}
    </section>
  );
}

function LimitSlider({
  id,
  label,
  device,
  percent,
  lowest,
  highest,
  total,
  used,
  warnAbove,
  missing,
  onChange,
  children,
}: {
  id: string;
  label: string;
  device?: string | null;
  percent: number;
  lowest: number;
  highest: number;
  total: number | null;
  used: number | null;
  /** Say so when more than the limit is in use now (RAM: work waits then). */
  warnAbove?: boolean;
  missing: string;
  onChange: (percent: number) => void;
  children: React.ReactNode;
}) {
  const over = warnAbove && total != null && used != null && used * 100 > total * percent;
  return (
    <div className="space-y-2">
      <div className="flex items-baseline justify-between gap-4">
        <label htmlFor={id} className="font-medium min-w-0">
          {label}
          {device && <span className="ml-2 text-xs font-normal text-muted-foreground break-words">{device}</span>}
        </label>
        <span className="tabular-nums font-semibold">{percent}%</span>
      </div>
      <input
        id={id}
        type="range"
        min={lowest}
        max={highest}
        step={1}
        value={percent}
        aria-valuetext={`${percent}%`}
        onChange={(e) => onChange(Number(e.target.value))}
        className="block w-full accent-brand"
      />
      <p className="text-xs tabular-nums">
        {total == null ? (
          <span className="text-muted-foreground">{missing}</span>
        ) : (
          <>
            <span>
              Up to {gb((total * percent) / 100)} of {gb(total)} GB
            </span>
            {used != null && (
              <span className={over ? "text-attention" : "text-muted-foreground"}>
                {" "}
                · {gb(used)} GB in use now ({Math.round((used * 100) / total)}%)
                {over && ", above the limit"}
              </span>
            )}
          </>
        )}
      </p>
      <p className="text-xs text-muted-foreground">{children}</p>
    </div>
  );
}
