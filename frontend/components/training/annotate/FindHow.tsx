"use client";

import Link from "next/link";
import { cn } from "cn";
import { Input } from "@/components/ui/input";
import type { LabelClass } from "@/lib/types";
import { NeedsModel } from "../ModelFiles";
import { SELECT } from "../styles";
import { TYPED, type useFind } from "./useFind";

const LONGEST_TEXT = 300; // backend training_typed.LONGEST_TEXT
const MODEL = "model "; // before a model's name in the list's values

/** What the AI looks for, and how sure it must be. */
export function FindHow({
  find,
  classes,
  onGo,
}: {
  find: ReturnType<typeof useFind>;
  classes: LabelClass[];
  /** Enter was pressed after typing what to look for. */
  onGo?: () => void;
}) {
  const { settings, change, models, typed } = find;
  const choose = (value: string) => {
    const model = models.find((m) => value === MODEL + m.name);
    if (model) change({ how: "model", model: model.name, confidence: Math.min(Math.max(model.result.confidence, 0.05), 0.95) });
    else if (value === "typed") change({ how: "typed", model: null, confidence: typed.confidence });
    else change({ how: "similar", model: null, confidence: 0.35 });
  };
  const percent = Math.round(settings.confidence * 100);
  return (
    <div className="space-y-2 text-sm">
      <label className="block space-y-1">
        <span className="text-xs text-muted-foreground">It looks for</span>
        <select
          value={settings.how === "model" ? MODEL + settings.model : settings.how}
          onChange={(e) => choose(e.target.value)}
          className={cn(SELECT, "w-full")}
        >
          <option value="similar">Plants like those I outlined</option>
          <option value="typed">What I type, such as “find weeds”</option>
          {models.map((m) => (
            <option key={m.name} value={MODEL + m.name}>
              What my model “{m.name}” knows
            </option>
          ))}
        </select>
      </label>
      {settings.how === "typed" && <WhatIsTyped find={find} classes={classes} onGo={onGo} />}
      {models.length === 0 && settings.how === "similar" && (
        <p className="text-xs text-muted-foreground">
          With about 20 finished images you can{" "}
          <Link href="/training/learn" className="font-medium text-brand underline-offset-4 hover:underline">
            train your own model
          </Link>
          : it finds more, and makes fewer mistakes.
        </p>
      )}
      {settings.how === "similar" && (
        <NeedsModel id="yoloe">To look for plants like those you outlined, it needs an AI model that is not on this computer yet.</NeedsModel>
      )}
      <label className="block space-y-1">
        <span className="flex justify-between text-xs text-muted-foreground">
          <span>How sure it must be</span>
          <span className="tabular-nums">{percent}%</span>
        </span>
        <input
          type="range"
          min={5}
          max={95}
          step={1}
          value={percent}
          onChange={(e) => change({ confidence: Number(e.target.value) / 100 })}
          className="block w-full accent-brand"
        />
        <span className="flex justify-between text-[11px] text-muted-foreground">
          <span>finds more</span>
          <span>makes fewer mistakes</span>
        </span>
      </label>
    </div>
  );
}

/** The words, and the AI that looks for them. */
function WhatIsTyped({ find, classes, onGo }: Parameters<typeof FindHow>[0]) {
  const { settings, change, typed, files, ready } = find;
  const nameOf = (ai: string) => files?.find((m) => m.id === ai)?.name ?? ai;
  return (
    <>
      <label className="block space-y-1">
        <span className="text-xs text-muted-foreground">Type what it should find</span>
        <Input
          value={settings.text}
          maxLength={LONGEST_TEXT}
          placeholder="find weeds"
          onChange={(e) => change({ how: "typed", text: e.target.value })}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.nativeEvent.isComposing) onGo?.();
          }}
          className="h-9"
        />
        <span className="block text-[11px] text-muted-foreground">{typed.hint}</span>
      </label>
      {classes.length > 1 && (
        <label className="block space-y-1">
          <span className="text-xs text-muted-foreground">Mark it as</span>
          <select
            value={settings.label ?? classes[0].name}
            onChange={(e) => change({ how: "typed", label: e.target.value })}
            className={cn(SELECT, "w-full")}
          >
            {classes.map((c) => (
              <option key={c.name}>{c.name}</option>
            ))}
          </select>
        </label>
      )}
      <label className="block space-y-1">
        <span className="text-xs text-muted-foreground">With this AI</span>
        <select
          value={typed.ai}
          onChange={(e) => {
            const other = TYPED.find((t) => t.ai === e.target.value);
            if (other) change({ how: "typed", ai: other.ai, confidence: other.confidence });
          }}
          className={cn(SELECT, "w-full")}
        >
          {TYPED.map(({ ai, needs }) => (
            <option key={ai} value={ai}>
              {ai === "words" ? "YOLOE-26" : nameOf(ai)}
              {files && !needs.every(ready) && " (not on this computer yet)"}
            </option>
          ))}
        </select>
      </label>
      {typed.needs.map((id) => (
        <NeedsModel key={id} id={id}>
          To look for what you type, it needs an AI model that is not on this computer yet.
        </NeedsModel>
      ))}
    </>
  );
}
