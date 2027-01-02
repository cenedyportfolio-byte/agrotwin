"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { FindSettings, LabelClass, TrainingModelFile, TypedAi } from "@/lib/types";
import { useModelFiles } from "../ModelFiles";

const KEPT = "agrotwin-training-find-2"; // in localStorage; another number when an AI counts its sureness in a new way
const FIRST: FindSettings = { how: "similar", model: null, text: "", ai: null, label: null, confidence: 0.35 };

/** Who can look for what is typed, the first choice first: the models each needs,
 * how sure it must be to begin with (each counts that in its own way), what kind
 * of words it understands, and whether it gives only boxes. */
export const TYPED: { ai: TypedAi; needs: TrainingModelFile["id"][]; confidence: number; hint: string; boxes?: boolean }[] = [
  {
    ai: "vlm",
    needs: ["vlm"],
    confidence: 0.35,
    hint: "Whole sentences are fine: “find the weeds, not the soybeans”. English works best.",
    boxes: true,
  },
  { ai: "sam3", needs: ["sam3"], confidence: 0.4, hint: "English names of things work best: “weed”. Or: “weeds, not soybeans”." },
  { ai: "words", needs: ["yoloe", "words"], confidence: 0.25, hint: "Simple English names of things work best: “weed”. Or: “weeds, not soybeans”." },
  {
    ai: "vlm_large",
    needs: ["vlm_large"],
    confidence: 0.35,
    hint: "Whole sentences are fine: “find the weeds, not the soybeans”. English works best.",
    boxes: true,
  },
];

function kept(): FindSettings {
  try {
    return { ...FIRST, ...JSON.parse(window.localStorage.getItem(KEPT) ?? "{}") };
  } catch {
    return FIRST;
  }
}

export const LEARNED = ["training-learned"];

/** How the AI looks for weeds: like those outlined already, for what is typed, or
 * with a model that was trained here. `asked`: the model in the address. */
export function useFind(classes: LabelClass[] = [], asked: string | null = null) {
  const learned = useQuery({ queryKey: LEARNED, queryFn: api.listLearnedModels });
  const { models: files, ready } = useModelFiles();
  const [settings, setSettings] = useState<FindSettings>(() => (asked ? { ...kept(), how: "model", model: asked, confidence: 0.35 } : kept()));
  const models = learned.data ?? [];
  const now: FindSettings = {
    ...settings,
    ai: settings.ai ?? TYPED.find((t) => t.needs.every(ready))?.ai ?? TYPED[0].ai,
    label: classes.some((c) => c.name === settings.label) ? settings.label : null,
  };
  if (now.how === "model" && !models.some((m) => m.name === now.model)) {
    now.how = "similar";
    now.model = null;
  }
  const change = (part: Partial<FindSettings>) => {
    const next = { ...now, ...part };
    window.localStorage.setItem(KEPT, JSON.stringify(next));
    setSettings(next);
  };
  const typed = TYPED.find((t) => t.ai === now.ai) ?? TYPED[0];
  /** What it needs is on this computer, and it was told what to look for. */
  const usable =
    now.how === "model" || (now.how === "similar" ? ready("yoloe") : typed.needs.every(ready) && now.text.trim() !== "");
  return { settings: now, change, models, typed, files, ready, usable };
}
