"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Grid3x3 } from "lucide-react";
import { cn } from "cn";
import { api } from "@/lib/api";
import { serverDay } from "@/lib/serverTime";
import type { TrainingWhere } from "@/lib/types";
import { useMe } from "@/lib/useMe";
import { AppShell } from "@/components/layout/AppShell";
import { AddedOrthophotos } from "@/components/training/AddedOrthophotos";
import { TrainingImages } from "@/components/training/TrainingImages";
import { SELECT } from "@/components/training/styles";

const TABS: { where: TrainingWhere; label: string }[] = [
  { where: "flights", label: "From a flight" },
  { where: "orthophotos", label: "From my disk" },
];

/** Admins: cuts orthophotos into square images for labelling and training
 * (backend training_service, training_orthophotos). */
export default function TrainingPage() {
  const { isAdmin, isPending } = useMe();
  return (
    <AppShell>
      <div className="mx-auto max-w-4xl px-4 py-5 sm:px-6 sm:py-8 space-y-6">
        <div>
          <h1 className="flex items-center gap-2 text-xl sm:text-2xl font-semibold">
            <Grid3x3 size={22} className="text-brand" /> Training OP
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Cut an orthophoto into square images, ready to label and to train a model with. Its bands and vegetation
            indices are cut on the same squares, so a label fits them all. The orthophoto itself is never changed.
          </p>
        </div>
        {isAdmin ? (
          <Training />
        ) : (
          !isPending && <p className="text-sm text-muted-foreground">Only an admin can make training images.</p>
        )}
      </div>
    </AppShell>
  );
}

function Training() {
  const [where, setWhere] = useState<TrainingWhere>("flights");
  // what was chosen under each tab; null: the newest
  const [chosen, setChosen] = useState<Record<TrainingWhere, string | null>>({ flights: null, orthophotos: null });
  const flights = useQuery({ queryKey: ["training-flights"], queryFn: api.listTrainingFlights });
  const orthophotos = useQuery({ queryKey: ["training-orthophotos"], queryFn: api.listTrainingOrthophotos });
  const list = where === "flights" ? flights : orthophotos;
  const id = (list.data?.find((s) => s.id === chosen[where]) ?? list.data?.[0])?.id ?? null;
  const choose = (next: string | null) => setChosen((c) => ({ ...c, [where]: next }));

  return (
    <>
      <section className="flex flex-col gap-4 rounded-xl border border-border bg-surface p-4 sm:p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="font-semibold text-sm">1. Orthophoto</h2>
          <div role="group" aria-label="Where the orthophoto is" className="flex rounded-lg border border-border bg-surface-2 p-0.5">
            {TABS.map((t) => (
              <button
                key={t.where}
                type="button"
                aria-pressed={where === t.where}
                onClick={() => setWhere(t.where)}
                className={cn(
                  "rounded-md px-3 py-1.5 text-sm transition-colors",
                  where === t.where ? "bg-brand text-white" : "text-muted-foreground hover:text-foreground",
                )}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>
        {list.isError && <p className="text-sm text-problem">{list.error.message}</p>}
        {list.isPending && <p className="text-sm text-muted-foreground">Loading…</p>}
        {where === "flights" && flights.data && (
          flights.data.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No flight has a map yet. Add an orthophoto under &ldquo;From my disk&rdquo;, or upload a flight.
            </p>
          ) : (
            <select aria-label="Flight" value={id ?? ""} onChange={(e) => choose(e.target.value)} className={cn(SELECT, "w-full")}>
              {flights.data.map((f) => (
                <option key={f.id} value={f.id}>
                  {[f.name, f.field_name, serverDay(f.survey_date)].filter(Boolean).join(" · ")}
                </option>
              ))}
            </select>
          )
        )}
        {/* stays in place under the other tab, so that a file goes on arriving */}
        <div hidden={where !== "orthophotos"}>
          <AddedOrthophotos
            list={orthophotos.data ?? []}
            id={where === "orthophotos" ? id : null}
            onChoose={(next) => setChosen((c) => ({ ...c, orthophotos: next }))}
          />
        </div>
      </section>
      {id && <TrainingImages key={`${where} ${id}`} where={where} id={id} />}
    </>
  );
}
