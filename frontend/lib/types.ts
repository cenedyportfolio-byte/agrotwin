import type { Geometry } from "geojson";

/** ndvi_map / exg_map: 5 m cells measured on a georeferenced mosaic; ndvi / exg: one sample per frame. */
export type AnalysisMethod = "ndvi_map" | "exg_map" | "ndvi" | "exg";

export interface FieldOut {
  id: string;
  farm_id: string;
  name: string;
  crop_type: string;
  boundary_geojson: string | null;
  area_hectares: number | null;
  center_lat: number | null;
  center_lon: number | null;
  /** Where the outline comes from: null, estimated around the photos; "flight_plan", the area drawn for the flight. */
  boundary_source: "flight_plan" | null;
  /** The flight-plan file's name. */
  boundary_file: string | null;
  created_at: string;
}

/** What was read from a flight-plan file (POST /api/fields/boundary-file/check). */
export interface BoundaryFileInfo {
  filename: string | null;
  kind: string;
  area_hectares: number;
  notes: string[];
}

/** A field outline set from (or taken back from) a flight-plan file. */
export interface BoundaryFileResult {
  field: FieldSummary;
  kind: string | null;
  notes: string[];
  /** Flights whose crop health is being checked again on the new outline. */
  rechecking: number;
}

export type UserRole = "admin" | "operator" | "farmer";

/** A login. admin: everything incl. accounts; operator: every farm; farmer: their own fields. */
export interface User {
  id: string;
  email: string;
  name: string | null;
  role: UserRole;
  is_active: boolean;
  created_at: string;
  /** The data agreement accepted (a hash of its text) and when. */
  consent_version?: string | null;
  consent_at?: string | null;
  /** A farmer who must accept the current data agreement before anything else. */
  consent_required?: boolean;
}

/** The data agreement in force (GET /api/auth/agreement; null when there is none). */
export interface Agreement {
  version: string;
  title: string;
  text: string;
  /** By the signed-in user, this version. */
  accepted: boolean;
  accepted_at: string | null;
}

/** What deleting an account removed. */
export interface AccountDeleted {
  deleted: boolean;
  fields: number;
  flights: number;
}

export interface FieldSummary extends FieldOut {
  /** The farmer whose field this is (null: not given to anyone yet — staff only). */
  owner_id: string | null;
  owner_name: string | null;
  latest_survey_id: string | null;
  latest_survey_status: string | null;
  healthy_area_percent: number | null;
  attention_area_percent: number | null;
  problem_area_percent: number | null;
  analysis_method: AnalysisMethod | null;
  analysis_is_mock: boolean | null;
  /** "Putnam County, TN" (US only; from the county boundaries kept on the server). */
  county?: string | null;
}

export interface Survey {
  id: string;
  field_id: string;
  name: string;
  survey_date: string | null;
  drone_model: string | null;
  image_count: number;
  frame_count: number;
  status: string;
  created_at: string;
}

export interface SurveyImage {
  id: string;
  survey_id: string;
  filename: string;
  band: string;
  lat: number | null;
  lon: number | null;
  altitude_m: number | null;
  captured_at: string | null;
  width: number | null;
  height: number | null;
  frame_key: string | null;
  vegetation_fraction: number | null;
  ndvi_mean: number | null;
  ndre_mean: number | null;
  gndvi_mean: number | null;
  gimbal_yaw_deg: number | null;
  gimbal_pitch_deg: number | null;
  rel_altitude_m: number | null;
  rtk_fix: string | null;
  rtk_std_m: number | null;
}

export interface SurveyAsset {
  id: string;
  survey_id: string;
  asset_type: string;
  /** tif | xyz (tile pyramid) | 3dtiles | geojson | … */
  format: string | null;
  bounds_geojson: string | null;
  source: string;
  public_url: string | null;
  created_at: string;
}

/** A ground control target (black/white checkerboard) found in the survey's photogrammetric
 * orthophoto: a GCP (40–60 cm, "GCP N") or a small marker (~17 cm, "M1", "M2", …). */
export interface GroundControlPoint {
  id: string;
  name: string;
  lat: number;
  lon: number;
  /** Surface height at the target, in the photogrammetry's own vertical datum. */
  height_m: number | null;
  source: string;
  score: number | null;
  /** Side length of the checkerboard, in metres (null on rows detected before sizes were stored). */
  size_m: number | null;
  /** source "surveyed" (the farmer's GCP file): measured with RTK — such points move the detailed map. */
  rtk?: boolean | null;
}

/** What was read from a GCP file (POST /api/surveys/{id}/gcp-file). */
export interface GcpFileInfo {
  format: "csv-latlon" | "csv-projected" | "odm";
  crs: string;
  rtk: boolean;
  notes: string[];
  odm_observations: number;
  queued?: boolean;
  filename?: string;
  points: { name: string; lat: number; lon: number; elevation_m: number | null }[];
}

/** One line of the flight check: what was measured from the photos and, when it should change, what to do next time. */
export interface FlightCheckItem {
  key: "height" | "detail" | "angle" | "front_overlap" | "side_overlap" | "coverage" | "sun" | "weather" | "gps" | "bands" | "days";
  label: string;
  status: "ok" | "warn" | "info";
  value: string;
  target: string | null;
  message: string | null;
}

/** How the flight was flown, from its photos' own data (GET /api/surveys/{id}/flight-check). Advice only. */
export interface FlightCheck {
  status: "good" | "check" | "unknown";
  summary: string;
  frames: number;
  items: FlightCheckItem[];
  /** The flight's weather is being looked up: ask again shortly. */
  pending?: boolean;
}

/** One forecast hour for spraying (GET /api/fields/{id}/spray-weather). */
export interface SprayHour {
  /** Local time at the field, "2026-10-15T07:00". */
  time: string;
  status: "good" | "marginal" | "bad" | "night";
  reason: string;
  wind_mph: number | null;
  gust_mph: number | null;
  temp_f: number | null;
  rain_in: number | null;
  rain_chance: number | null;
}

export interface SprayWindow {
  start: string;
  end: string;
  hours: number;
}

/** The next two days for spraying: a weather guide, the label decides. */
export interface SprayWeather {
  available: boolean;
  reason?: string;
  source?: string;
  timezone?: string | null;
  hours?: SprayHour[];
  windows?: SprayWindow[];
  next_window?: SprayWindow | null;
  limits?: { wind_min_mph: number; wind_max_mph: number; gust_max_mph: number; max_temp_f: number; rain_free_hours: number };
}

/** A soil map unit inside the field (USDA soil survey). */
export interface SoilUnit {
  mukey: string;
  symbol: string | null;
  name: string;
  acres: number;
  /** % of the field. */
  share: number;
  drainage: string | null;
  hydrologic_group: string | null;
  slope_pct: number | null;
  flooding: string | null;
  water_table_cm: number | null;
  soil: string | null;
  texture: string | null;
  organic_matter_pct: number | null;
  ph: number | null;
  sand_pct: number | null;
  silt_pct: number | null;
  clay_pct: number | null;
}

/** A spot of the latest flight and the soil it mostly lies on. */
export interface SoilSpot {
  zone_id: string;
  type: string;
  severity: string;
  acres: number;
  mukey: string;
  symbol: string | null;
  soil: string | null;
  drainage: string | null;
  share: number;
}

/** GET /api/fields/{id}/soil. */
export interface FieldSoil {
  status: "ok" | "none" | "fetching" | "unavailable" | "no_outline" | "off";
  source?: string;
  units?: SoilUnit[];
  geojson?: { type: "FeatureCollection"; features: { type: "Feature"; geometry: import("geojson").Geometry; properties: { mukey: string; symbol: string | null; drainage: string | null } }[] };
  /** The largest spots of the latest flight, with their soil. */
  spots?: SoilSpot[];
  /** Every spot of the latest flight, counted per soil (mukey). */
  spots_by_soil?: Record<string, { count: number; acres: number }>;
  checked_at?: string;
}

/** GET /api/fields/{id}/satellite: the field's average NDVI on each clear Sentinel-2 pass. */
export interface SatelliteTimeline {
  status: "ok" | "fetching" | "unavailable" | "no_outline" | "too_small" | "off";
  season: { start: string; end: string };
  points: { date: string; ndvi: number; p10: number | null; p90: number | null; clear: number | null }[];
  passes: number;
  cloudy: number;
  flights: { survey_id: string; name: string; date: string }[];
  progress: { done: number; todo: number } | null;
  checked_at: string | null;
  source: string;
}

/** How the detailed map compares with the surveyed points (gcp_correction_service). */
export interface GcpCheck {
  file: GcpFileInfo | null;
  report: {
    rtk: boolean;
    status: "none" | "waiting" | "no_match" | "check_only" | "applied" | "aligned" | "rejected";
    message: string;
    model: { shift_m: number; rotation_deg: number; scale: number; rms_m: number; points_used: number } | null;
    points: {
      name: string;
      lat: number;
      lon: number;
      used: boolean;
      matched: string | null;
      before_m: number | null;
      after_m: number | null;
    }[];
  } | null;
}

/** The ~17 cm markers (M1, M2, …), as opposed to the 40–60 cm GCPs. */
export function isMarker(g: GroundControlPoint): boolean {
  return g.size_m != null && g.size_m < 0.3;
}

export interface SurveyAvailability {
  rgb_images: boolean;
  gps_metadata: boolean;
  multispectral: boolean;
  nir: boolean;
  red_edge: boolean;
  thermal: boolean;
  orthomosaic: boolean;
  model_3d: boolean;
  pointcloud: boolean;
  gnss_ppk: boolean;
  dsm: boolean;
  vector_overlays: boolean;
  /** An OpenDroneMap detailed map is imported: making it again replaces it (the current one stays until then). */
  detailed_map?: boolean;
  /** That detailed map has OpenDroneMap's PDF report (api.reportUrl). */
  report?: boolean;
}

/** A copy of one of the flight's maps cut along the field outline, for datasets (backend crop_service). */
export interface CroppedMap {
  kind: "detailed" | "quick";
  layer: string;
  filename: string;
  folder: string;
  size_bytes: number;
  made_at: string;
}

/** Training OP (admins): a flight's maps, or an orthophoto added from a disk. */
export type TrainingWhere = "flights" | "orthophotos";

/** How an orthophoto is cut into images (backend training_service.Options). */
export interface TrainingOptions {
  kind: "detailed" | "quick" | "imported" | "added";
  layer: string;
  /** Layers cut with it, on the same squares. */
  also: string[];
  area: "field" | "full";
  tile_px: number;
  overlap_percent: number;
  /** both: a set of JPG and one of TIFF for each layer, with the same pieces. */
  format: "both" | "jpg" | "png" | "tif";
  quality: number;
  edges: "shift" | "mirror";
  max_empty_percent: number;
}

export interface TrainingFlight {
  id: string;
  name: string;
  field_name: string | null;
  survey_date: string | null;
}

export interface TrainingOrthophoto {
  id: string;
  /** With the maps added to it. */
  size_bytes: number;
  added_at: string;
  /** Those maps: NIR, NDVI, ... */
  layers: string[];
  /** Maps of the same field can be added to it. */
  is_rgb: boolean;
}

export interface TrainingMap {
  kind: TrainingOptions["kind"];
  layer: string;
  width: number;
  height: number;
  gsd_cm: number | null;
  /** Colours, not measurements. */
  picture: boolean;
  /** The layer whose pixels it is cut in: maps with the same one show the same squares. */
  grid: string;
}

export interface TrainingSet {
  name: string;
  folder: string;
  /** Sets with the same one hold the same images of different maps or file types. */
  group: string;
  made_at: string;
  /** How many are in the folder now. */
  images: number;
  left_out: number;
  /** Of the grid; null in sets from before this was kept. */
  rows: number | null;
  columns: number | null;
  size_bytes: number;
  gsd_cm: number | null;
  /** Of the map: larger when it was enlarged to the RGB map's pixels. */
  map_gsd_cm: number | null;
  /** How many pixels its plants are off their place in the RGB images; null: not measured. */
  shift_px: number | null;
  options: TrainingOptions;
  /** Made larger by an AI, from another set (backend training_enhance). */
  enhanced: { method: EnhanceMethod; scale: number; made_from: string | null } | null;
  /** The map its images were put together to. */
  stitched: { x: number; y: number; width: number; height: number; size_bytes: number } | null;
  /** File names of a few of its images. */
  samples: string[];
}

/** The ways to make images larger (backend training_upscale.METHODS). */
export type EnhanceMethod = "localsr" | "realesrgan" | "bicubic";

/** The AIs that look for what somebody typed (backend training_typed.NEEDS). */
export type TypedAi = "sam3" | "vlm" | "vlm_large" | "words";

/** An AI model, or a program, Training OP can use (backend training_models). */
export interface TrainingModelFile {
  id: "localsr" | "realesrgan" | "sam" | "yoloe" | TypedAi | "yolo" | "xanylabeling";
  name: string;
  use: "enhance" | "label" | "words" | "train" | "program";
  about: string;
  file: string;
  url: string;
  size_bytes: number;
  licence: string;
  credit: string | null;
  state: "missing" | "downloading" | "ready" | "damaged";
  received_bytes: number;
  /** Why the last download ended. */
  error: string | null;
  /** Why this computer can't use it. */
  problem: string | null;
  /** The page of the program it runs in, when that is what is missing. */
  get: string | null;
  /** What a person does to get it, where AgroTwin can't download it. */
  steps: string[];
  /** Where that person puts the file. */
  folder: string | null;
}

/** How far the labels of an image are. check: an AI drew some, and nobody has looked at them yet. */
export type LabelState = "open" | "started" | "check" | "done";

/** A kind of images a group can be looked at in: the photo, the enhanced photo, NIR ... */
export interface TrainingShown {
  /** Of the set. */
  name: string;
  layer: string;
  format: "jpg" | "png" | "tif";
  /** How much larger its images are than the labels' pixels. */
  scale: number;
  method: EnhanceMethod | null;
  title: string;
  made_at: string;
}

/** Cut images of the same squares, whatever map they show: they share their labels. */
export interface TrainingImagesId {
  where: TrainingWhere;
  source_id: string;
  group: string;
}

export interface TrainingProject extends TrainingImagesId {
  source_name: string;
  /** A flight's. */
  field_id: string | null;
  images: number;
  /** Pixels of an image's side, in which the labels are. */
  size: number;
  gsd_cm: number | null;
  counts: Record<LabelState, number>;
  /** In the finished images. */
  shapes: number;
  shapes_all: number;
  classes: string[];
  shown: TrainingShown[];
}

/** A job of Training OP that is not a flight's (backend training_jobs). */
export interface TrainingJob extends ProcessingJob {
  kind: "enhance" | "label" | "learn";
  result: Record<string, number | string>;
}

/** A map made of these images, or the one they were cut from: where it lies in the orthophoto's pixels. */
export interface TrainingMapLayer {
  id: string;
  /** What it shows: RGB, NIR, NDVI ... */
  layer: string;
  /** How it was enhanced; null: a map as it is. */
  method: EnhanceMethod | null;
  /** Its pixels for each one of the orthophoto: 0.5 for a band that is half as fine. */
  scale: number;
  left: number;
  top: number;
  width: number;
  height: number;
  gsd_cm: number | null;
  size_bytes: number;
  version: string;
}

/** A label: corners in the pixels of the image as it was cut. */
export interface LabelShape {
  label: string;
  type: "polygon" | "rectangle";
  points: [number, number][];
  /** Drawn by a model, and not looked at yet. */
  ai: boolean;
  /** How sure the model was, 0 to 1. */
  score: number | null;
  /** What another program keeps with it: sent back as it came. */
  more: Record<string, unknown>;
}

export interface ImageLabels {
  name: string;
  shapes: LabelShape[];
  /** A person says it is finished. */
  checked: boolean;
  state: LabelState;
  revision: string;
  /** Labels of a kind AgroTwin doesn't show: they stay in the file. */
  others: number;
}

export interface LabelClass {
  name: string;
  color: string;
  shapes: number;
}

export interface LabelledImage {
  name: string;
  row: number;
  column: number;
  /** Its corner in the map. */
  x: number;
  y: number;
  state: LabelState;
  shapes: number;
}

export interface LabelsOverview {
  group: string;
  folder: string;
  /** There are label files. */
  started: boolean;
  size: number;
  gsd_cm: number | null;
  shown: TrainingShown[];
  classes: LabelClass[];
  counts: Record<LabelState, number>;
  images: LabelledImage[];
}

/** All labels in the orthophoto's pixels: [class, 1 if an AI drew it and nobody looked, x1, y1, x2, y2, ...]. */
export interface LabelsOnMap {
  classes: { name: string; color: string }[];
  shapes: number[][];
}

/** The plant at a click: its outline, and other outlines that could be meant, the smallest first. */
export interface PlantOutline {
  by: "sam" | "colour";
  best: number;
  outlines: [number, number][][];
}

/** How the AI looks for weeds. */
export interface FindSettings {
  /** similar: to those outlined already; model: with one that was trained here; typed: for what is in `text`. */
  how: "similar" | "model" | "typed";
  model: string | null;
  text: string;
  /** typed: who looks for it. */
  ai: TypedAi | null;
  /** typed: the class of what it finds; null: the first one. */
  label: string | null;
  confidence: number;
}

/** X-AnyLabeling on the computer AgroTwin runs on (backend training_xany). */
export interface LabelProgram {
  /** This page is open on that computer, where the program would open. */
  here: boolean;
  problem: string | null;
  /** The problem: it is not on that computer yet. */
  missing: boolean;
  /** What went wrong, when it was opened and ended by itself. */
  ended: string | null;
}

/** A model trained here on one's own labels (backend training_learn). */
export interface LearnedModel {
  name: string;
  made_at: string;
  classes: string[];
  pictures: { layer: string; method: EnhanceMethod | null; scale: number; title: string; gsd_cm: number | null; px: number };
  sources: { group: string; title?: string; images: number }[];
  images: { train: number; test: number; without: number };
  shapes: { train: number; test: number };
  /** False: it was tested on the images it learned from. */
  own_test: boolean;
  result: { precision: number; recall: number; map50: number; map: number; confidence: number; rounds: number };
  seconds: number;
  base: string;
  licence: string;
  size_bytes: number;
}

/** The field line images are cut inside of (backend training_line). */
export interface TrainingLine {
  /** `field`: that of a field in AgroTwin on the same ground. */
  made_from: "photos" | "flight_plan" | "field" | "drawn" | "file";
  /** Of the field or the file. */
  name: string | null;
  /** By somebody, or kept from the first images; false: found by itself. */
  chosen: boolean;
  area_hectares: number;
}

export interface TrainingSource {
  maps: TrainingMap[];
  sets: TrainingSet[];
  line: TrainingLine | null;
  /** It has coordinates. */
  can_have_line: boolean;
  /** What is cut unless somebody says otherwise. */
  area: TrainingOptions["area"];
}

/** A corner, in shares of the map's width and height. */
export type Corner = [number, number];

/** The field line as it lies on the map. */
export interface TrainingLineOnMap {
  width: number;
  height: number;
  /** The outer ring, then holes. */
  rings: Corner[][];
  line: TrainingLine | null;
  /** Those in AgroTwin with a line on this ground. */
  fields: { id: string; name: string; area_hectares: number | null }[];
}

export interface TrainingEstimate {
  rows: number;
  columns: number;
  images: number;
  left_out: number;
  /** The names of the sets this would make. */
  folders: string[];
  /** A set that is there already: the new ones get its images. */
  joins: string | null;
  /** Sets that hold these images of one of the maps. */
  already: string[];
}

/** How much of the computer AgroTwin may use, in % (admins, Settings). */
export interface ResourceLimits {
  ram_percent: number;
  gpu_percent: number;
  lowest: number;
  highest: number;
  /** Chosen on the Settings page; else the server's default. */
  saved: boolean;
  ram_total_bytes: number | null;
  ram_used_bytes: number | null;
  /** null without an NVIDIA GPU. */
  gpu_name: string | null;
  gpu_total_bytes: number | null;
  gpu_used_bytes: number | null;
}

export interface DetectionZone {
  id: string;
  type: string;
  severity: string;
  confidence: number;
  geometry: Geometry;
  recommended_action: string;
}

/** Crop-row geometry / canopy closure / weed-candidate status measured on the orthomosaic (backend weed_service). */
export interface RowMetrics {
  method: string;
  status: "measured" | "canopy_closed" | "rows_not_locked" | "rows_not_found" | "no_rgb_orthomosaic" | "error";
  reason: string;
  row_orientation_deg: number | null;
  row_spacing_m: number | null;
  row_signal: number | null;
  lock_fraction: number | null;
  row_cover_percent: number | null;
  midrow_cover_percent: number | null;
  canopy_closure_percent: number | null;
  vegetation_cover_percent: number | null;
  inter_row_vegetation_percent: number | null;
  candidate_count: number;
  candidate_area_m2: number;
}

export interface AnalysisMetrics {
  rows?: RowMetrics;
  detectors?: { installed: string[]; ran: Record<string, number>; note: string };
  vegetation_mask?: { status: string; reason: string };
}

export interface AnalysisResult {
  survey_id: string;
  analysis_summary: {
    healthy_area_percent: number;
    attention_area_percent: number;
    problem_area_percent: number;
  };
  method: AnalysisMethod;
  is_mock: boolean;
  detections: DetectionZone[];
  metrics: AnalysisMetrics;
}

export interface DetectorStatus {
  models_dir: string;
  installed: {
    name: string;
    task: string;
    framework: string;
    labels: string[];
    trained_on: string;
    input_gsd_m: number | null;
    ready: boolean;
    problem: string | null;
  }[];
  note: string;
}

export interface KnowledgeSource {
  title: string;
  section: string;
  snippet: string;
  score: number;
}

/** Zone types produced by trained detectors are "<model name>:<label>". */
export const WEED_CANDIDATE = "weed_candidate";
export function isWeedZone(type: string): boolean {
  return type === WEED_CANDIDATE || type.includes(":");
}

export interface ProcessingStep {
  key: string;
  label: string;
  status: "pending" | "complete" | "failed";
  /** Progress within a long step ("matching the photos (stage 4 of 13)"). */
  note?: string;
  /** When the step started and finished (UTC from the server; see serverTime). */
  started_at?: string;
  done_at?: string;
}

/** How far a running job is, for the progress bar. */
export interface JobProgress {
  /** 0–100 of all the job's work (steps weighted by how long they usually take). */
  percent: number;
  /** 0–1 of the step under way, while the worker reports it. */
  step_fraction: number | null;
  /** "Placing the photos on the map - 340 of 850 photos". */
  detail: string | null;
}

export type JobStatus =
  | "PENDING"
  | "QUEUED"
  | "UPLOADING"
  | "PROCESSING"
  | "GENERATING_ORTHOMOSAIC"
  | "GENERATING_ANALYSIS"
  | "COMPLETED"
  | "FAILED";

export interface ProcessingJob {
  id: string;
  survey_id: string;
  status: JobStatus | string;
  current_step: string | null;
  steps: ProcessingStep[];
  error_message: string | null;
  /** The technical reason (staff only). */
  error_detail?: string | null;
  created_at: string | null;
  updated_at: string | null;
  queued_at?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  /** Where it is in line, while it waits (GET /api/surveys/{id}/job only). */
  queue?: JobQueuePlace | null;
  progress?: JobProgress | null;
}

/** Where a waiting job is in line (backend queue_service.position). */
export interface JobQueuePlace {
  /** Jobs running or waiting before it. */
  ahead: number;
  /** Estimated from recent jobs; null without history. */
  wait_minutes: number | null;
  /** "8 pm–6 am": the hours detailed maps start in. */
  hours: string | null;
  /** "8 pm": waiting for those hours. */
  starts_at: string | null;
}

/** A job in the staff queue view (GET /api/queue). */
export interface QueueJob {
  id: string;
  survey_id: string;
  survey_name: string | null;
  field_id: string | null;
  field_name: string | null;
  owner: string | null;
  queue: "quick" | "detailed";
  kind: string;
  status: JobStatus | string;
  step: string | null;
  note: string | null;
  photos: number;
  /** 1 = next to start on its queue. */
  place: number | null;
  wait_minutes: number | null;
  queued_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  error_message: string | null;
}

export interface QueueOverview {
  /** Running, then waiting in the order they will run. */
  jobs: QueueJob[];
  /** Finished in the last few days, newest first. */
  recent: QueueJob[];
  settings: {
    detailed_enabled: boolean;
    /** Why on or off, e.g. "Docker is not installed" (automatic when AGROTWIN_ODM_ENABLED is not set). */
    detailed_status?: string | null;
    detailed_workers: number;
    detailed_hours: string | null;
    detailed_hours_setting: string | null;
    detailed_open_now: boolean;
  };
}

export interface FieldBoundaryResponse {
  field_id: string;
  boundary: Geometry | null;
  center_lat: number | null;
  center_lon: number | null;
  area_hectares: number | null;
}

export interface AskResponse {
  question: string;
  answer: string;
  /** "template" or "ollama:<model>" — which responder actually produced the answer. */
  responder: string;
  /** Knowledge-base passages that matched the question (shown as sources). */
  sources: KnowledgeSource[];
  context_used: Record<string, unknown>;
  /** The field map's Ask AI: the places the answer points to, tagged [P1], [P2], ... in its text. */
  places?: MapPlace[];
}

/** A numbered pin from the field map's Ask AI (backend/app/services/map_places.py):
 * a place the app measured or the farmer typed, never one the AI made up. */
export interface MapPlace {
  /** The answer's tag: [P<n>]. */
  n: number;
  kind: "problem" | "attention" | "weed" | "model" | "target" | "part" | "photo" | "point";
  label: string;
  detail: string;
  lat: number;
  lon: number;
  /** The zone's, target's or photo's id. */
  ref_id: string | null;
}
