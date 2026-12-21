import { create } from "zustand";
import type { MapPlace } from "@/lib/types";

export type ViewMode = "field-map" | "3d-twin" | "photorealistic";

export type LayerKey =
  | "fieldBoundary"
  | "mesh"
  | "orthomosaic"
  | "ndvi"
  | "problemZones"
  | "weedAreas"
  | "rgbPoints"
  | "cropDensity"
  | "ndre"
  | "gndvi"
  | "dsm"
  | "pointCloud"
  | "vectorOverlays"
  | "vegetationMask"
  | "gcps"
  | "bandGreen"
  | "bandRed"
  | "bandRedEdge"
  | "bandNir"
  | "falseColor"
  | "alignmentCheck";

type ShowKey =
  | "showFieldBoundary"
  | "showMesh"
  | "showOrthomosaic"
  | "showNdvi"
  | "showProblemZones"
  | "showWeedAreas"
  | "showRgbPoints"
  | "showCropDensity"
  | "showNdre"
  | "showGndvi"
  | "showDsm"
  | "showPointCloud"
  | "showVectorOverlays"
  | "showVegetationMask"
  | "showGcps"
  | "showBandGreen"
  | "showBandRed"
  | "showBandRedEdge"
  | "showBandNir"
  | "showFalseColor"
  | "showAlignmentCheck";

interface DigitalTwinState extends Record<ShowKey, boolean> {
  mode: ViewMode;
  setMode: (mode: ViewMode) => void;

  advanced: boolean;
  toggleAdvanced: () => void;

  /** Which photo map is shown when a flight has both: the detailed map (default) or the quick map. */
  mapVersion: MapVersion;
  setMapVersion: (version: MapVersion) => void;

  selectedDetectionId: string | null;
  setSelectedDetectionId: (id: string | null) => void;

  /** Ask AI's pins: the places of the answer shown on the map (PlaceLayer). */
  aiPlaces: MapPlace[];
  /** The pin picked in the Ask AI panel: highlighted and named on the map. */
  aiFocus: number | null;
  setAiPlaces: (places: MapPlace[], focus?: number | null) => void;

  /** A one-off camera move asked for by the mobile app; `seq` makes a repeat count. */
  cameraRequest: CameraRequest | null;
  requestCamera: (request: { kind: "home" } | { kind: "point"; lat: number; lon: number }) => void;

  toggleLayer: (key: LayerKey) => void;
}

export type MapVersion = "detailed" | "quick";

export type CameraRequest = ({ kind: "home" } | { kind: "point"; lat: number; lon: number }) & { seq: number };

const LAYER_STATE_KEY: Record<LayerKey, ShowKey> = {
  fieldBoundary: "showFieldBoundary",
  mesh: "showMesh",
  orthomosaic: "showOrthomosaic",
  ndvi: "showNdvi",
  problemZones: "showProblemZones",
  weedAreas: "showWeedAreas",
  rgbPoints: "showRgbPoints",
  cropDensity: "showCropDensity",
  ndre: "showNdre",
  gndvi: "showGndvi",
  dsm: "showDsm",
  pointCloud: "showPointCloud",
  vectorOverlays: "showVectorOverlays",
  vegetationMask: "showVegetationMask",
  gcps: "showGcps",
  bandGreen: "showBandGreen",
  bandRed: "showBandRed",
  bandRedEdge: "showBandRedEdge",
  bandNir: "showBandNir",
  falseColor: "showFalseColor",
  alignmentCheck: "showAlignmentCheck",
};

export const useDigitalTwinStore = create<DigitalTwinState>((set) => ({
  mode: "field-map",
  setMode: (mode) => set({ mode }),

  advanced: false,
  toggleAdvanced: () => set((s) => ({ advanced: !s.advanced })),

  mapVersion: "detailed",
  setMapVersion: (mapVersion) => set({ mapVersion }),

  selectedDetectionId: null,
  setSelectedDetectionId: (id) => set({ selectedDetectionId: id }),

  aiPlaces: [],
  aiFocus: null,
  setAiPlaces: (aiPlaces, aiFocus = null) => set({ aiPlaces, aiFocus }),

  cameraRequest: null,
  requestCamera: (request) => set((s) => ({ cameraRequest: { ...request, seq: (s.cameraRequest?.seq ?? 0) + 1 } })),

  showFieldBoundary: true,
  showMesh: true,
  showOrthomosaic: true,
  showNdvi: false,
  showProblemZones: true,
  showWeedAreas: true,
  showRgbPoints: true,
  showCropDensity: false,
  showNdre: false,
  showGndvi: false,
  showDsm: false,
  showPointCloud: false,
  showVectorOverlays: true,
  showVegetationMask: false,
  showGcps: true,
  showBandGreen: false,
  showBandRed: false,
  showBandRedEdge: false,
  showBandNir: false,
  showFalseColor: false,
  showAlignmentCheck: false,

  toggleLayer: (key) =>
    set((s) => {
      const stateKey = LAYER_STATE_KEY[key];
      return { [stateKey]: !s[stateKey] };
    }),
}));
