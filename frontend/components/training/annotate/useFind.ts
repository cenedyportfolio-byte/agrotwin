"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { FindSettings } from "@/lib/types";

const KEPT = "agrotwin-training-find"; // in localStorage
const FIRST: FindSettings = { how: "similar", model: null, confidence: 0.35 };

function kept(): FindSettings {
  try {
    return { ...FIRST, ...JSON.parse(window.localStorage.getItem(KEPT) ?? "{}") };
  } catch {
    return FIRST;
  }
}

export const LEARNED = ["training-learned"];

/** How the AI looks for weeds: like those outlined already, or with a model that
 * was trained here. `asked`: the model in the address. */
export function useFind(asked: string | null = null) {
  const learned = useQuery({ queryKey: LEARNED, queryFn: api.listLearnedModels });
  const [settings, setSettings] = useState<FindSettings>(() =>
    asked ? { how: "model", model: asked, confidence: 0.35 } : kept(),
  );
  const models = learned.data ?? [];
  const model = models.find((m) => m.name === settings.model) ?? null;
  const now: FindSettings = settings.how === "model" && !model ? { ...settings, how: "similar", model: null } : settings;
  const change = (part: Partial<FindSettings>) => {
    const next = { ...now, ...part };
    window.localStorage.setItem(KEPT, JSON.stringify(next));
    setSettings(next);
  };
  return { settings: now, change, models };
}
