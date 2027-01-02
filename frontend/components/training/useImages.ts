"use client";

import { useState } from "react";
import { useSearchParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { TrainingImagesId, TrainingProject } from "@/lib/types";

const LAST = "agrotwin-training-images"; // in localStorage: the images chosen last, on any of the pages

function last(): Partial<TrainingImagesId> {
  try {
    return JSON.parse(window.localStorage.getItem(LAST) ?? "{}");
  } catch {
    return {};
  }
}

/** The address of a page of Training OP with these images chosen. */
export function imagesHref(page: string, { where, source_id, group }: TrainingImagesId, more: Record<string, string> = {}): string {
  return `${page}?${new URLSearchParams({ from: where, id: source_id, group, ...more })}`;
}

export const PROJECTS = ["training-projects"];

/** To be called when images were made or deleted: every page asks again. */
export function useImagesChanged() {
  const qc = useQueryClient();
  return () => {
    for (const key of ["training-source", "training-estimate", "training-maps", "training-labels", ...PROJECTS])
      qc.invalidateQueries({ queryKey: [key] });
  };
}

/** The cut images the pages Enhance, Map and Annotate work on: those in the
 * address, else the ones chosen last, else the newest. */
export function useImages() {
  const params = useSearchParams();
  const [before] = useState(last);
  const list = useQuery({ queryKey: PROJECTS, queryFn: api.listTrainingProjects });
  const from = params.get("from");
  const asked = { where: from, source_id: params.get("id"), group: params.get("group") };
  const among = (wanted: { where?: string | null; source_id?: string | null; group?: string | null }) =>
    list.data?.find((p) => p.where === wanted.where && p.source_id === wanted.source_id && p.group === wanted.group) ??
    list.data?.find((p) => p.where === wanted.where && p.source_id === wanted.source_id && !wanted.group);
  const images = (from ? among(asked) : undefined) ?? among(before) ?? list.data?.[0] ?? null;
  /** In the address, so that a reload or a link shows the same. */
  const choose = (next: TrainingProject) => {
    window.localStorage.setItem(LAST, JSON.stringify({ where: next.where, source_id: next.source_id, group: next.group }));
    window.history.replaceState(null, "", imagesHref(window.location.pathname, next));
  };
  return { list, images, choose };
}
