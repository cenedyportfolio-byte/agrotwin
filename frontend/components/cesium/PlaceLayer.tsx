"use client";
/* eslint-disable @typescript-eslint/no-explicit-any -- Cesium is loaded at runtime (lib/loadCesium.ts), as in the other layers */

import { useEffect } from "react";
import type { MapPlace } from "@/lib/types";

/** Pin colours: a zone's pin has the zone's colour on the map (DetectionLayer),
 * every other place is blue. */
export const PLACE_COLOR: Record<MapPlace["kind"], string> = {
  problem: "#ef4444",
  attention: "#eab308",
  weed: "#a855f7",
  model: "#a855f7",
  target: "#2563eb",
  part: "#2563eb",
  photo: "#2563eb",
  point: "#2563eb",
};

/** The number on a pin: dark on the yellow attention pins, white on the rest. */
export const placeTextColor = (kind: MapPlace["kind"]) => (kind === "attention" ? "#1c1917" : "#ffffff");

const FOCUS = "#facc15";
/** The pin's head, in screen pixels (the picked pin is drawn larger). */
const HEAD_PX = 26;
const FOCUS_HEAD_PX = 32;
/** Room around the pin for its rings and shadow. */
const PAD_PX = 5;
/** Drawn at twice the size and shown at half, so the number stays sharp. */
const DRAW_SCALE = 2;
/** Every pin is named with the camera this close; the picked pin at any distance. */
const LABEL_MAX_M = 150;

const ID_PREFIX = "ai-place-";
const entityId = (n: number) => `${ID_PREFIX}${n}`;

/** A map pin: a round head with the place's number and a point at the place itself. */
function pinImage(place: MapPlace, focused: boolean): { canvas: HTMLCanvasElement; height: number } {
  const head = focused ? FOCUS_HEAD_PX : HEAD_PX;
  const w = head + 2 * PAD_PX;
  const h = Math.round(head * 1.45) + 2 * PAD_PX;
  const canvas = document.createElement("canvas");
  canvas.width = w * DRAW_SCALE;
  canvas.height = h * DRAW_SCALE;
  const ctx = canvas.getContext("2d");
  if (!ctx) return { canvas, height: h };
  ctx.scale(DRAW_SCALE, DRAW_SCALE);
  // a sharp join at the point would reach past the padding
  ctx.lineJoin = "round";

  const cx = w / 2;
  const cy = PAD_PX + head / 2;
  const r = head / 2;
  const tipY = h - PAD_PX;
  // the two lines from the point meet the head where they touch it
  const a = Math.acos(r / (tipY - cy));
  const outline = () => {
    ctx.beginPath();
    ctx.moveTo(cx, tipY);
    ctx.arc(cx, cy, r, Math.PI / 2 + a, Math.PI / 2 - a + 2 * Math.PI);
    ctx.closePath();
  };

  outline();
  ctx.shadowColor = "rgba(0, 0, 0, 0.45)";
  ctx.shadowBlur = 4;
  ctx.shadowOffsetY = 1;
  ctx.fillStyle = PLACE_COLOR[place.kind];
  ctx.fill();
  ctx.shadowColor = "transparent";
  if (focused) {
    ctx.lineWidth = 6;
    ctx.strokeStyle = FOCUS;
    ctx.stroke();
    outline();
    ctx.fillStyle = PLACE_COLOR[place.kind];
    ctx.fill();
  }
  ctx.lineWidth = 2;
  ctx.strokeStyle = "#ffffff";
  ctx.stroke();

  ctx.fillStyle = placeTextColor(place.kind);
  ctx.font = `700 ${place.n >= 10 ? Math.round(head * 0.42) : Math.round(head * 0.5)}px sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(String(place.n), cx, cy + 0.5);
  return { canvas, height: h };
}

export interface PlaceLayerProps {
  viewer: any;
  Cesium: any;
  ready: boolean;
  /** The places of the Ask AI answer on show (digitalTwinStore.aiPlaces). */
  places: MapPlace[];
  /** The pin picked in the Ask AI panel or on the map: drawn larger, ringed and named. */
  focus: number | null;
  /** Terrain height of the field's ground plane (0 on the flat Field Map globe). */
  groundHeight?: number;
}

/** Ask AI's numbered pins on the field map. Each pin's point sits on the
 * place, clamped to the ground like the ground control targets (GcpLayer), and
 * is drawn over every other layer so a drape or mesh never hides it. */
export function PlaceLayer({ viewer, Cesium, ready, places, focus, groundHeight = 0 }: PlaceLayerProps) {
  useEffect(() => {
    if (!viewer || !Cesium || !ready || viewer.isDestroyed()) return undefined;
    const ids: string[] = [];
    // the picked pin last, so it is drawn over a pin next to it
    const ordered = [...places].sort((a, b) => Number(a.n === focus) - Number(b.n === focus));
    for (const place of ordered) {
      const id = entityId(place.n);
      const focused = place.n === focus;
      const pin = pinImage(place, focused);
      viewer.entities.removeById(id);
      viewer.entities.add({
        id,
        position: Cesium.Cartesian3.fromDegrees(place.lon, place.lat, groundHeight),
        billboard: {
          image: pin.canvas,
          scale: 1 / DRAW_SCALE,
          heightReference: Cesium.HeightReference.CLAMP_TO_GROUND,
          verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
          // the image has PAD_PX below the point: move it down so the point is on the place
          pixelOffset: new Cesium.Cartesian2(0, PAD_PX),
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
        },
        label: {
          heightReference: Cesium.HeightReference.CLAMP_TO_GROUND,
          text: `${place.n}. ${place.label}`,
          font: "600 12px sans-serif",
          fillColor: focused ? Cesium.Color.BLACK : Cesium.Color.WHITE,
          showBackground: true,
          backgroundColor: focused ? Cesium.Color.fromCssColorString(FOCUS) : Cesium.Color.BLACK.withAlpha(0.7),
          backgroundPadding: new Cesium.Cartesian2(6, 3),
          verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
          pixelOffset: new Cesium.Cartesian2(0, -(pin.height - PAD_PX + 4)),
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
          distanceDisplayCondition: new Cesium.DistanceDisplayCondition(
            0,
            focused ? Number.MAX_VALUE : LABEL_MAX_M
          ),
        },
        description: `${place.label} — ${place.detail}`,
      });
      ids.push(id);
    }
    return () => {
      if (viewer.isDestroyed()) return;
      for (const id of ids) viewer.entities.removeById(id);
    };
  }, [viewer, Cesium, ready, places, focus, groundHeight]);

  return null;
}

/** The pin number a click or tap at `click` (canvas pixels) landed on, if any. */
export function placeAt(viewer: any, click: { x: number; y: number }): number | null {
  const picked = viewer.scene.pick(click)?.id?.id;
  if (typeof picked !== "string" || !picked.startsWith(ID_PREFIX)) return null;
  const n = Number(picked.slice(ID_PREFIX.length));
  return Number.isInteger(n) ? n : null;
}
