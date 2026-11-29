"use client";

import { Plus, Minus, LocateFixed } from "lucide-react";
import { useDigitalTwinStore } from "@/lib/digitalTwinStore";

/** Google Maps-style zoom in / zoom out / locate-my-field controls.
 *  Sits at the bottom-right of the map, above the status bar. */
export function MapControls() {
  const requestCamera = useDigitalTwinStore((s) => s.requestCamera);

  /** Zoom by moving the camera height closer to / further from the ground.
   *  Uses Cesium's camera.zoomIn() / camera.zoomOut(). */
  const zoom = (direction: "in" | "out") => {
    const viewer = (window as any).__agrotwinViewer;
    if (!viewer || viewer.isDestroyed()) return;

    const camera = viewer.camera;
    const height = camera.positionCartographic.height;
    const amount = height * 0.4;
    if (direction === "in") {
      camera.zoomIn(amount);
    } else {
      camera.zoomOut(amount);
    }
  };

  return (
    <div className="pointer-events-auto flex flex-col rounded-xl border border-border bg-surface/90 shadow-lg backdrop-blur overflow-hidden">
      <button
        onClick={() => zoom("in")}
        className="flex items-center justify-center w-9 h-9 sm:w-10 sm:h-10 text-foreground hover:bg-surface-2/80 transition-colors"
        aria-label="Zoom in"
        title="Zoom in"
      >
        <Plus size={18} />
      </button>
      <div className="border-t border-border" />
      <button
        onClick={() => zoom("out")}
        className="flex items-center justify-center w-9 h-9 sm:w-10 sm:h-10 text-foreground hover:bg-surface-2/80 transition-colors"
        aria-label="Zoom out"
        title="Zoom out"
      >
        <Minus size={18} />
      </button>
      <div className="border-t border-border" />
      <button
        onClick={() => requestCamera({ kind: "home" })}
        className="flex items-center justify-center w-9 h-9 sm:w-10 sm:h-10 text-brand hover:bg-surface-2/80 transition-colors"
        aria-label="Center on field"
        title="Center on field"
      >
        <LocateFixed size={18} />
      </button>
    </div>
  );
}
