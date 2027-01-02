/** The maps of Training OP by layer (backend crop_service.LAYERS, training_orthophotos):
 * how people read their names, and which one a file from the disk seems to be. */

import type { EnhanceMethod } from "@/lib/types";

const NAMES: Record<string, string> = {
  "": "RGB", // an orthophoto from the disk
  GREEN: "Green",
  RED: "Red",
  RED_EDGE: "Red edge",
  FALSE_COLOR: "False color",
  DSM: "Height map (DSM)",
  DTM: "Ground height (DTM)",
};

export function layerName(layer: string): string {
  return NAMES[layer] ?? layer.replaceAll("_", " ");
}

const WAYS: Record<EnhanceMethod, string> = {
  localsr: "LocalSR (AI)",
  realesrgan: "Real-ESRGAN (AI)",
  bicubic: "Normal enlarging",
};

/** The way images were made larger. */
export function wayName(method: EnhanceMethod | null): string {
  return method ? WAYS[method] : "Enhanced";
}

/** Measurements, not photos: a band, an index or heights. */
export function isMeasured(layer: string): boolean {
  return !["", "RGB", "FALSE_COLOR"].includes(layer);
}

/** "NIR, LocalSR (AI) 2×": a map or images that were enhanced. */
export function enhancedName(layer: string, method: EnhanceMethod | null, scale: number | undefined): string {
  return `${layerName(layer)}, ${wayName(method)} ${scale}×`;
}

/** "RGB, Green and NIR" */
export function layerNames(layers: string[]): string {
  return new Intl.ListFormat("en-GB").format(layers.map(layerName)); // no comma before "and"
}

/** The bands and indices of a flight's own maps: the same names for files from a disk. */
export const BANDS_AND_INDICES = ["GREEN", "RED", "RED_EDGE", "NIR", "NDVI", "NDRE", "GNDVI"];
/** A flight's other maps: they are cut in their own pixels. */
export const OTHER_MAPS = ["FALSE_COLOR", "DSM", "DTM"];
/** The indices AgroTwin makes, and the bands it needs (backend training_orthophotos.INDICES). */
const MADE_FROM: Record<string, string[]> = { NDVI: ["NIR", "RED"], NDRE: ["NIR", "RED_EDGE"], GNDVI: ["NIR", "GREEN"] };

/** The indices that are not among these maps, but can be made from them. */
export function indicesToMake(layers: string[]): string[] {
  return Object.keys(MADE_FROM).filter((index) => !layers.includes(index) && MADE_FROM[index].every((b) => layers.includes(b)));
}
const OTHER_INDICES = ["SAVI", "OSAVI", "MSAVI", "EVI", "LCI", "NDWI", "EXG", "VARI", "GLI", "TGI", "NGRDI", "RGBVI"];

/** What a file seems to hold, by its name: "RGB", a band, an index or one of OTHER_MAPS; null: the name doesn't say. */
export function guessLayer(filename: string): string | null {
  const name = filename.replace(/\.tiff?$/i, "");
  const split = (text: string) => text.toUpperCase().split(/[^A-Z0-9]+/).filter(Boolean);
  const words = [...split(name), ...split(name.replace(/([a-z])([A-Z])/g, "$1 $2"))]; // ExG is one word, mapRedEdge three
  const has = (...any: string[]) => any.some((word) => words.includes(word));
  const last = words.at(-1); // a letter alone means a band only there, as in DJI's ..._MS_G.TIF
  const index = words.find((word) => /^(NDVI|NDRE|GNDVI)$/.test(word) || OTHER_INDICES.includes(word));
  if (index) return index;
  if (has("RGB")) return "RGB";
  if (has("DTM")) return "DTM";
  if (has("DSM", "DEM")) return "DSM";
  if (has("CHM")) return "CHM"; // canopy height
  if (has("CIR", "FALSE", "FALSECOLOR")) return "FALSE_COLOR";
  if (has("REDEDGE", "EDGE") || last === "RE") return "RED_EDGE";
  if (has("NIR", "INFRARED")) return "NIR";
  if (has("GREEN") || last === "G") return "GREEN";
  if (has("RED") || last === "R") return "RED";
  return has("ORTHOMOSAIC", "ORTHOPHOTO") ? "RGB" : null;
}
