"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Loader2, Pencil, Plus, Trash2 } from "lucide-react";
import { cn } from "cn";
import { api } from "@/lib/api";
import type { LabelClass, LabelsOverview, TrainingImagesId } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { many } from "../states";

// seen on green leaves, brown soil and yellow straw alike (backend training_labels.COLOURS)
const COLORS = ["#ff2bd6", "#00e5ff", "#ffe600", "#ff7a00", "#4d7cff", "#ff3b30", "#ffffff", "#b28dff", "#00ffa8", "#8a4b00"];

interface Row {
  key: number;
  name: string;
  color: string;
  was: string | null;
  used: number;
}

export function Dot({ color, className }: { color: string; className?: string }) {
  return <span className={cn("size-3 shrink-0 rounded-full border border-black/40", className)} style={{ background: color }} />;
}

/** The kinds of plants that are labelled: to choose one, and to change them. */
export function ClassList({
  images,
  classes,
  active = null,
  onChoose,
  before,
  onChanged,
}: {
  images: TrainingImagesId;
  classes: LabelClass[];
  /** The one new labels get. */
  active?: string | null;
  onChoose?: (name: string) => void;
  /** To be done before they are changed: the labels on the screen must be saved. */
  before?: () => Promise<void>;
  onChanged: (now: LabelsOverview) => void;
}) {
  const [rows, setRows] = useState<Row[] | null>(null); // while they are edited
  const save = useMutation({
    mutationFn: async (wanted: Row[]) => {
      await before?.();
      return api.setLabelClasses(images, wanted.map(({ name, color, was }) => ({ name, color, was })));
    },
    onSuccess: (now) => {
      setRows(null);
      onChanged(now);
    },
  });
  const begin = (more: boolean) => {
    save.reset();
    const now = classes.map((c, key) => ({ key, name: c.name, color: c.color, was: c.name, used: c.shapes }));
    setRows(more ? [...now, fresh(now)] : now);
  };
  const edit = (key: number, part: Partial<Row>) => setRows((all) => all && all.map((r) => (r.key === key ? { ...r, ...part } : r)));

  if (rows)
    return (
      <form
        className="space-y-2"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate(rows);
        }}
      >
        {rows.map((row) => (
          <div key={row.key} className="flex items-center gap-1.5">
            <input
              type="color"
              aria-label={`Colour of ${row.name || "the new class"}`}
              value={row.color}
              onChange={(e) => edit(row.key, { color: e.target.value })}
              className="h-8 w-9 shrink-0 cursor-pointer rounded border border-border bg-transparent p-0.5"
            />
            <Input
              aria-label="Name"
              placeholder="Name, such as waterhemp"
              autoFocus={row.was === null}
              required
              maxLength={60}
              value={row.name}
              onChange={(e) => edit(row.key, { name: e.target.value })}
            />
            <Button
              variant="ghost"
              size="icon"
              aria-label={`Remove ${row.name || "this class"}`}
              title={row.used ? `In use: ${many(row.used, "label")}` : "Remove"}
              disabled={row.used > 0 || rows.length === 1}
              onClick={() => setRows(rows.filter((r) => r.key !== row.key))}
            >
              <Trash2 />
            </Button>
          </div>
        ))}
        <div className="flex flex-wrap gap-1.5">
          <Button size="sm" type="submit" disabled={save.isPending}>
            {save.isPending && <Loader2 className="animate-spin" />} Save
          </Button>
          <Button size="sm" variant="outline" onClick={() => setRows([...rows, fresh(rows)])}>
            <Plus /> Another
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setRows(null)}>
            Cancel
          </Button>
        </div>
        {save.error && <p className="text-xs text-problem">{save.error.message}</p>}
      </form>
    );
  return (
    <div className="space-y-1.5">
      <ul className="space-y-0.5">
        {classes.map((c, i) => {
          const row = (
            <>
              <Dot color={c.color} />
              <span className="min-w-0 flex-1 truncate text-left">{c.name}</span>
              <span className="text-xs text-muted-foreground tabular-nums">
                {onChoose ? i < 9 && <kbd className="rounded border border-border px-1">{i + 1}</kbd> : many(c.shapes, "label")}
              </span>
            </>
          );
          const style = "flex w-full items-center gap-2 rounded-md px-2 py-1 text-sm";
          return (
            <li key={c.name}>
              {onChoose ? (
                <button
                  type="button"
                  aria-pressed={active === c.name}
                  onClick={() => onChoose(c.name)}
                  className={cn(style, active === c.name ? "bg-brand/15 font-medium" : "hover:bg-surface-2")}
                >
                  {row}
                </button>
              ) : (
                <div className={cn(style, "px-0")}>{row}</div>
              )}
            </li>
          );
        })}
      </ul>
      <div className="flex gap-1.5">
        <Button size="xs" variant="outline" onClick={() => begin(true)}>
          <Plus /> New class
        </Button>
        <Button size="xs" variant="ghost" onClick={() => begin(false)}>
          <Pencil /> Change
        </Button>
      </div>
    </div>
  );
}

function fresh(rows: Row[]): Row {
  return {
    key: Math.max(-1, ...rows.map((r) => r.key)) + 1,
    name: "",
    color: COLORS.find((c) => !rows.some((r) => r.color.toLowerCase() === c)) ?? COLORS[rows.length % COLORS.length],
    was: null,
    used: 0,
  };
}
