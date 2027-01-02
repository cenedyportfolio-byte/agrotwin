import type { LabelState } from "@/lib/types";

/** How far an image is, in words and in the colour of its square on the map. */
export const STATES: Record<LabelState, { label: string; hint: string; color: string }> = {
  open: { label: "Not started", hint: "no labels yet", color: "#9ca3af" },
  started: { label: "Started", hint: "has labels, not marked as done", color: "#3b82f6" },
  check: { label: "To check", hint: "labelled by AI, nobody has looked yet", color: "#f59e0b" },
  done: { label: "Done", hint: "finished: used for training", color: "#22c55e" },
};

export const STATE_ORDER: LabelState[] = ["done", "check", "started", "open"];

/** "1 label", "2,004 labels" */
export const many = (n: number, one: string) => `${n.toLocaleString()} ${n === 1 ? one : `${one}s`}`;

/** "r013_c008": an image's place in the grid, the end of its name. */
export function shortName(name: string): string {
  return name.match(/r\d+_c\d+$/)?.[0] ?? name;
}
