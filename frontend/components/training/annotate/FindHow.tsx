"use client";

import Link from "next/link";
import { cn } from "cn";
import { NeedsModel } from "../ModelFiles";
import { SELECT } from "../styles";
import type { useFind } from "./useFind";

/** What the AI looks for, and how sure it must be. */
export function FindHow({ find }: { find: ReturnType<typeof useFind> }) {
  const { settings, change, models } = find;
  const choose = (name: string) => {
    const model = models.find((m) => m.name === name);
    change(
      model
        ? { how: "model", model: model.name, confidence: Math.min(Math.max(model.result.confidence, 0.05), 0.95) }
        : { how: "similar", model: null, confidence: 0.35 },
    );
  };
  const percent = Math.round(settings.confidence * 100);
  return (
    <div className="space-y-2 text-sm">
      <label className="block space-y-1">
        <span className="text-xs text-muted-foreground">It looks for</span>
        <select
          value={settings.how === "model" ? (settings.model ?? "") : ""}
          onChange={(e) => choose(e.target.value)}
          className={cn(SELECT, "w-full")}
        >
          <option value="">Plants like those I outlined</option>
          {models.map((m) => (
            <option key={m.name} value={m.name}>
              What my model “{m.name}” knows
            </option>
          ))}
        </select>
      </label>
      {models.length === 0 && (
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
