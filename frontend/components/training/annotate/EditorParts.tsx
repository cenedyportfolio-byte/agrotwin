"use client";

import {
  Hand,
  Lasso,
  MousePointer2,
  Pentagon,
  RectangleHorizontal,
  Trash2,
  WandSparkles,
  X,
  type LucideIcon,
} from "lucide-react";
import { cn } from "cn";
import type { LabelClass } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Dot } from "./ClassList";
import type { Shape } from "./shapes";
import type { Tool } from "./Stage";

export const TOOLS: { tool: Tool; key: string; label: string; icon: LucideIcon; hint: string }[] = [
  { tool: "ai", key: "q", label: "AI click", icon: WandSparkles, hint: "Click on a weed: its outline is drawn for you. Or drag a box around it." },
  { tool: "polygon", key: "p", label: "Polygon", icon: Pentagon, hint: "Click along the edge of the weed, corner by corner." },
  { tool: "free", key: "f", label: "Freehand", icon: Lasso, hint: "Draw around the weed in one go, without letting go." },
  { tool: "box", key: "r", label: "Box", icon: RectangleHorizontal, hint: "Drag a box around the weed. A polygon is more exact." },
  {
    tool: "select",
    key: "v",
    label: "Change",
    icon: MousePointer2,
    hint: "Click on a label, then drag its corners. Drag a side to add a corner, right-click on a corner to remove it.",
  },
  { tool: "hand", key: "m", label: "Move", icon: Hand, hint: "Drag the image. Turn the wheel to zoom." },
];

export function ToolBar({ tool, onChoose }: { tool: Tool; onChoose: (tool: Tool) => void }) {
  return (
    <div
      role="toolbar"
      aria-label="Tools"
      className="flex shrink-0 gap-1 overflow-x-auto border-t border-border bg-surface p-1.5 md:flex-col md:border-t-0 md:border-r"
    >
      {TOOLS.map(({ tool: t, key, label, icon: Icon, hint }) => (
        <button
          key={t}
          type="button"
          aria-pressed={tool === t}
          title={`${hint} (${key.toUpperCase()})`}
          onClick={() => onChoose(t)}
          className={cn(
            "flex min-w-14 flex-1 flex-col items-center gap-0.5 rounded-lg px-1 py-1.5 text-[11px] leading-tight md:flex-none",
            tool === t ? "bg-brand text-primary-foreground" : "text-muted-foreground hover:bg-surface-2 hover:text-foreground",
          )}
        >
          <Icon size={18} /> {label}
        </button>
      ))}
    </div>
  );
}

const MOST_ROWS = 300; // of a list: more would make the page slow

/** The labels of the image, by name. */
export function LabelList({
  shapes,
  classes,
  selected,
  checked,
  onSelect,
  onRemove,
}: {
  shapes: Shape[];
  classes: LabelClass[];
  selected: number | null;
  checked: boolean;
  onSelect: (id: number) => void;
  onRemove: (id: number) => void;
}) {
  return (
    <ul className="space-y-0.5 text-sm">
      {shapes.slice(0, MOST_ROWS).map((s, i) => (
        <li key={s.id} className={cn("flex items-center rounded-md", s.id === selected ? "bg-brand/15" : "hover:bg-surface-2")}>
          <button
            type="button"
            aria-pressed={s.id === selected}
            onClick={() => onSelect(s.id)}
            className="flex min-w-0 flex-1 items-center gap-2 px-2 py-1 text-left"
          >
            <span className="w-5 text-right text-xs text-muted-foreground tabular-nums">{i + 1}</span>
            <Dot color={classes.find((c) => c.name === s.label)?.color ?? "#fff"} />
            <span className="truncate">{s.label}</span>
            {s.ai && !checked && (
              <span className="rounded bg-attention/20 px-1 text-[11px] whitespace-nowrap" title="Drawn by the AI, not checked yet">
                AI{s.score != null && ` ${Math.round(s.score * 100)}%`}
              </span>
            )}
          </button>
          <Button variant="ghost" size="icon-xs" aria-label={`Delete label ${i + 1}`} onClick={() => onRemove(s.id)}>
            <Trash2 />
          </Button>
        </li>
      ))}
      {shapes.length > MOST_ROWS && (
        <li className="px-2 text-xs text-muted-foreground">and {(shapes.length - MOST_ROWS).toLocaleString()} more</li>
      )}
    </ul>
  );
}

const KEYS: [string, string][] = [
  ["Q, P, F, R, V, M", "the tools, from top to bottom"],
  ["1 – 9", "class for new labels, and for the chosen one"],
  ["Space", "done, and on to the next image"],
  ["D or →, A or ←", "next, previous image"],
  ["S", "let the AI look for weeds in this image"],
  ["T", "the same image in another band or map"],
  ["H", "hide the labels, show them again"],
  ["Delete", "delete the chosen label"],
  ["Ctrl + Z, Ctrl + Y", "undo, redo"],
  ["Enter, Backspace, Esc", "polygon: finish it, last corner back, cancel it"],
  ["Shift + click", "AI click: this belongs to the plant too"],
  ["Right-click", "AI click: this does not belong to it"],
  ["+ and −", "AI click: larger or smaller outline"],
  ["Wheel, two fingers", "zoom"],
  ["Ctrl + drag, middle button", "move the image"],
];

export function Help({ onClose }: { onClose: () => void }) {
  return (
    <div className="absolute inset-0 z-20 flex items-center justify-center bg-black/50 p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-label="Keys"
        className="max-h-full w-full max-w-lg overflow-y-auto rounded-xl border border-border bg-surface p-4 shadow-lg"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-2 flex items-center justify-between">
          <h2 className="font-semibold">Keys</h2>
          <Button variant="ghost" size="icon" aria-label="Close" onClick={onClose}>
            <X />
          </Button>
        </div>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
          {KEYS.map(([key, what]) => (
            <div key={key} className="contents">
              <dt className="font-medium whitespace-nowrap">{key}</dt>
              <dd className="text-muted-foreground">{what}</dd>
            </div>
          ))}
        </dl>
      </div>
    </div>
  );
}
