"use client";

import { useState } from "react";
import { PencilLine } from "lucide-react";
import { formatArea } from "@/lib/farm";
import type { TrainingLine, TrainingSource, TrainingWhere } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { LineEditor } from "./LineEditor";

/** Where a line comes from, to be read after "Field line: ". */
export function lineOrigin({ made_from, name }: TrainingLine): string {
  switch (made_from) {
    case "photos":
      return "around the flight's photos";
    case "flight_plan":
      return "from the flight plan";
    case "field":
      return `of the field ${name}`;
    case "drawn":
      return "drawn by hand";
    case "file":
      return name ? `from ${name}` : "from a file";
  }
}

/** The line images are cut inside of: which one it is, and the editor to choose another. */
export function FieldLine({
  where,
  id,
  source,
  area,
  busy,
  onChosen,
}: {
  where: TrainingWhere;
  id: string;
  source: TrainingSource;
  /** What is chosen to be cut. */
  area: TrainingSource["area"];
  /** Images are being cut inside it. */
  busy: boolean;
  /** Another line, or none any more. */
  onChosen: () => void;
}) {
  const [open, setOpen] = useState(false);
  const { line } = source;
  if (!source.can_have_line)
    return (
      <p className="text-xs text-muted-foreground sm:col-span-2">
        This file has no coordinates, so a field line can&apos;t be laid on it: the whole map is cut.
      </p>
    );
  return (
    <div className="space-y-3 text-sm sm:col-span-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <p className="min-w-0 break-words">
          <span className="font-medium">Field line:</span>{" "}
          {line ? (
            <>
              {lineOrigin(line)} <span className="text-muted-foreground">· {formatArea(line.area_hectares)}</span>
            </>
          ) : (
            "none yet, so the whole map is cut"
          )}
        </p>
        <Button size="sm" variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
          <PencilLine /> {open ? "Close" : line ? "Show or change it" : "Add the field line"}
        </Button>
      </div>
      {line && source.area === "full" && area === "full" && (
        <p className="text-xs text-muted-foreground">
          {source.sets.length > 0
            ? "The images you have show the whole map, so the whole map is cut again."
            : "This map ends at a field line already, so all of it is cut."}{" "}
          For the line, choose &ldquo;Inside the green field line&rdquo;.
        </p>
      )}
      {open && <LineEditor where={where} id={id} busy={busy} onChosen={onChosen} />}
    </div>
  );
}
