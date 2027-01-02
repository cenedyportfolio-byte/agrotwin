import type {
  AccountDeleted,
  Agreement,
  AnalysisResult,
  AskResponse,
  BoundaryFileInfo,
  BoundaryFileResult,
  CroppedMap,
  ResourceLimits,
  DetectorStatus,
  FieldBoundaryResponse,
  FieldOut,
  FieldSoil,
  FieldSummary,
  FlightCheck,
  GcpCheck,
  GcpFileInfo,
  GroundControlPoint,
  ProcessingJob,
  QueueOverview,
  SatelliteTimeline,
  SprayWeather,
  Survey,
  SurveyAsset,
  SurveyAvailability,
  SurveyImage,
  Corner,
  EnhanceMethod,
  FindSettings,
  ImageLabels,
  LabelClass,
  LabelProgram,
  LabelShape,
  LabelsOnMap,
  LabelsOverview,
  LearnedModel,
  PlantOutline,
  TrainingEstimate,
  TrainingFlight,
  TrainingImagesId,
  TrainingJob,
  TrainingLineOnMap,
  TrainingMapLayer,
  TrainingModelFile,
  TrainingOptions,
  TrainingOrthophoto,
  TrainingProject,
  TrainingShown,
  TrainingSource,
  TrainingWhere,
  User,
  UserRole,
} from "@/lib/types";

// a wrong password at sign-in is a 401 too, but means "try again", not "signed out"
const NO_SIGN_IN_REDIRECT = ["/api/auth/login"];

/** Signed out (or the session ran out): back to the sign-in page, then here. */
function toSignIn(path: string) {
  if (typeof window === "undefined" || NO_SIGN_IN_REDIRECT.includes(path)) return;
  if (window.location.pathname === "/login") return;
  const next = window.location.pathname + window.location.search;
  // a full load on purpose: nothing cached for the old session survives
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign(`/login?next=${encodeURIComponent(next)}`);
}

/** The backend's answer to a farmer who has not accepted the data agreement (auth.CONSENT_REQUIRED). */
const CONSENT_REQUIRED = "Accept the data agreement";

/** The data agreement changed (or was never accepted): read and accept it, then back here. */
function toAgreement() {
  if (typeof window === "undefined" || window.location.pathname === "/agreement") return;
  const next = window.location.pathname + window.location.search;
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign(`/agreement?next=${encodeURIComponent(next)}`);
}

/** An error answer from the backend, with its HTTP status (a network failure is a plain Error). */
export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

// next.config.ts rewrites /api/* to the FastAPI backend, so plain relative
// paths work from both the browser and (during SSR) the Next.js server.
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (res.status === 401) toSignIn(path);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      // response body wasn't JSON
    }
    if (res.status === 403 && detail.startsWith(CONSENT_REQUIRED)) toAgreement();
    throw new ApiError(detail || `Request failed (${res.status})`, res.status);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function postJson<T>(path: string, body: unknown, method = "POST"): Promise<T> {
  return request<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

/** Files per request when uploading a flight: keeps each request well under
 * proxy/body limits and lets progress advance batch by batch. */
export const UPLOAD_BATCH_SIZE = 20;

/** An orthophoto goes to the server in pieces of this size: whole ones are
 * often larger than the proxy lets through. */
const PIECE_BYTES = 32 * 1024 * 1024;

/** Adds an orthophoto from this computer to Training OP, under the name in
 * `about`, or a band or index (`layer`) to the orthophoto it belongs to. A piece
 * that does not arrive is sent again; the server says how much it has. */
async function addOrthophoto(
  file: File,
  about: { filename: string; belongs_to?: string; layer?: string },
  onProgress: (share: number) => void,
  signal: AbortSignal,
): Promise<TrainingOrthophoto> {
  const { upload_id } = await postJson<{ upload_id: string }>("/api/training/uploads", { ...about, size_bytes: file.size });
  const url = `/api/training/uploads/${upload_id}`;
  try {
    let at = 0;
    let failures = 0;
    while (at < file.size) {
      const form = new FormData();
      form.append("file", file.slice(at, at + PIECE_BYTES));
      try {
        at = (await request<{ received: number }>(`${url}?offset=${at}`, { method: "POST", body: form, signal })).received;
        failures = 0;
        onProgress(at / file.size);
      } catch (err) {
        // the server said no, or it was cancelled: no use in trying again
        if (signal.aborted || (err instanceof ApiError && err.status < 500) || ++failures >= 5) throw err;
        await new Promise((resolve) => setTimeout(resolve, 1000 * failures));
      }
    }
    return await request<TrainingOrthophoto>(`${url}/finish`, { method: "POST", signal });
  } catch (err) {
    request(url, { method: "DELETE" }).catch(() => {}); // what arrived is of no use
    throw err;
  }
}

function trainingUrl(where: TrainingWhere, id: string): string {
  return `/api/training/${where}/${encodeURIComponent(id)}`;
}

/** Cut images of the same squares (a "group"): enhancing, the map, labels. */
function imagesUrl({ where, source_id, group }: TrainingImagesId): string {
  return `${trainingUrl(where, source_id)}/groups/${encodeURIComponent(group)}`;
}

/** Somebody else, or the AI, changed the labels of this image meanwhile. `now`: as they are. */
export class LabelsChanged extends Error {
  constructor(readonly now: ImageLabels) {
    super("The labels of this image were changed meanwhile.");
  }
}

async function saveLabels(
  images: TrainingImagesId,
  name: string,
  labels: { shapes: LabelShape[]; checked: boolean; revision: string },
): Promise<ImageLabels> {
  const url = `${imagesUrl(images)}/labels/images/${encodeURIComponent(name)}`;
  const res = await fetch(url, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(labels),
  });
  if (res.status === 409) throw new LabelsChanged(((await res.json()) as { now: ImageLabels }).now);
  if (res.status === 401) toSignIn(url);
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(typeof body?.detail === "string" ? body.detail : `Not saved (${res.status})`, res.status);
  return body as ImageLabels;
}

/** A part of an image, enlarged with `method`: as a picture's address. */
async function compareWays(
  images: TrainingImagesId,
  part: { layer: string; name: string; method: EnhanceMethod; scale: number; x: number; y: number; size: number },
): Promise<string> {
  const res = await fetch(`${imagesUrl(images)}/compare?${new URLSearchParams(Object.entries(part).map(([k, v]) => [k, String(v)]))}`);
  if (!res.ok) throw new ApiError((await res.json().catch(() => null))?.detail ?? `Not possible (${res.status})`, res.status);
  const blob = await res.blob();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as string);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}

/** Files of labels in one request: the server takes 1,000 parts at most. */
const LABEL_FILES = 500;

export interface ImportedLabels {
  /** Images that got labels. */
  images: number;
  /** Images that had some already. */
  kept: number;
  /** Files of other images. */
  unknown: number;
  shapes: number;
}

/** Label files of another program. A YOLO file says only the number of a class: classes.txt goes along with each batch. */
async function importLabels(images: TrainingImagesId, files: File[], replace: boolean): Promise<ImportedLabels> {
  const classes = files.filter((f) => f.name.toLowerCase() === "classes.txt");
  const others = files.filter((f) => !classes.includes(f));
  const sum: ImportedLabels = { images: 0, kept: 0, unknown: 0, shapes: 0 };
  for (let i = 0; i < Math.max(1, others.length); i += LABEL_FILES) {
    const form = new FormData();
    for (const file of [...classes, ...others.slice(i, i + LABEL_FILES)]) form.append("files", file);
    form.append("replace", String(replace));
    const got = await request<ImportedLabels>(`${imagesUrl(images)}/labels/import`, { method: "POST", body: form });
    for (const key of Object.keys(sum) as (keyof ImportedLabels)[]) sum[key] += got[key];
  }
  return sum;
}

/** A job is still being worked on by the backend (poll it). */
export function isJobActive(job: ProcessingJob | null | undefined): boolean {
  return !!job && !["COMPLETED", "FAILED", "PENDING", "UPLOADING"].includes(job.status);
}

export const api = {
  // --- sign-in and accounts ---
  /** `remember` false: the session cookie ends when the browser closes (a shared computer). */
  login: (email: string, password: string, remember = true) =>
    postJson<{ user: User; token: string }>("/api/auth/login", { email, password, remember }),
  logout: () => postJson<{ signed_out: boolean }>("/api/auth/logout", {}),
  me: () => request<User>("/api/auth/me"),
  changePassword: (currentPassword: string, newPassword: string) =>
    postJson<{ changed: boolean }>("/api/auth/password", {
      current_password: currentPassword,
      new_password: newPassword,
    }),
  /** The data agreement in force and whether this user accepted it; null when there is none. */
  getAgreement: () => request<Agreement | null>("/api/auth/agreement"),
  acceptAgreement: (version: string) => postJson<User>("/api/auth/agreement", { version }),
  /** Deletes the signed-in user's account with all their fields, flights and maps. */
  deleteAccount: (password: string, confirm: string) => postJson<AccountDeleted>("/api/auth/delete-account", { password, confirm }),
  /** Admin: deletes an account with all its data; `confirm` is the account's email, typed. */
  deleteUser: (userId: string, confirm: string) => postJson<AccountDeleted>(`/api/users/${userId}/delete`, { confirm }),
  listUsers: () => request<User[]>("/api/users"),
  listFarmers: () => request<User[]>("/api/users/farmers"),
  createUser: (user: { email: string; name?: string; role: UserRole; password: string }) =>
    postJson<User>("/api/users", user),
  updateUser: (userId: string, patch: { name?: string; role?: UserRole; is_active?: boolean; password?: string }) =>
    request<User>(`/api/users/${userId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),

  listFields: () => request<FieldSummary[]>("/api/fields"),
  getField: (fieldId: string) => request<FieldSummary>(`/api/fields/${fieldId}`),
  createField: (name: string, cropType: string, ownerId?: string) =>
    postJson<FieldOut>("/api/fields", { name, crop_type: cropType, owner_id: ownerId }),
  deleteField: (fieldId: string) => request<{ deleted: string }>(`/api/fields/${fieldId}`, { method: "DELETE" }),
  updateField: (fieldId: string, patch: { name?: string; crop_type?: string; owner_id?: string }) =>
    request<FieldSummary>(`/api/fields/${fieldId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),
  listFieldSurveys: (fieldId: string) => request<Survey[]>(`/api/fields/${fieldId}/surveys`),
  /** Reads a flight-plan file (KMZ/KML) without attaching it; `fieldId` compares it with that field. */
  checkBoundaryFile: (file: File, fieldId?: string) => {
    const form = new FormData();
    form.append("file", file);
    if (fieldId) form.append("field_id", fieldId);
    return request<BoundaryFileInfo>("/api/fields/boundary-file/check", { method: "POST", body: form });
  },
  /** The field's outline from the flight plan; the field's finished flights are checked again on it. */
  attachBoundaryFile: (fieldId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<BoundaryFileResult>(`/api/fields/${fieldId}/boundary-file`, { method: "POST", body: form });
  },
  /** Back to the outline estimated around the photos. */
  /** The next two days for spraying at the field (a weather guide; the label decides). */
  getSprayWeather: (fieldId: string) => request<SprayWeather>(`/api/fields/${fieldId}/spray-weather`),
  /** The soil under the field (USDA soil survey), and the soil under each spot. */
  getSoil: (fieldId: string) => request<FieldSoil>(`/api/fields/${fieldId}/soil`),
  /** The field's crop greenness on each clear Sentinel-2 pass of the season. */
  getSatellite: (fieldId: string) => request<SatelliteTimeline>(`/api/fields/${fieldId}/satellite`),
  removeBoundaryFile: (fieldId: string) =>
    request<BoundaryFileResult>(`/api/fields/${fieldId}/boundary-file`, { method: "DELETE" }),

  listSurveys: () => request<Survey[]>("/api/surveys"),
  getSurvey: (surveyId: string) => request<Survey>(`/api/surveys/${surveyId}`),
  createSurvey: (fieldId: string, name: string, droneModel?: string) =>
    postJson<Survey>("/api/surveys", { field_id: fieldId, name, drone_model: droneModel }),
  deleteSurvey: (surveyId: string) => request<{ deleted: string }>(`/api/surveys/${surveyId}`, { method: "DELETE" }),

  uploadSurveyImages: (surveyId: string, files: File[]) => {
    const form = new FormData();
    for (const file of files) form.append("files", file);
    return request<SurveyImage[]>(`/api/surveys/${surveyId}/images`, { method: "POST", body: form });
  },
  listSurveyImages: (surveyId: string) => request<SurveyImage[]>(`/api/surveys/${surveyId}/images`),

  uploadSurveyAsset: (surveyId: string, assetType: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    const query = new URLSearchParams({ asset_type: assetType });
    return request<SurveyAsset>(`/api/surveys/${surveyId}/assets?${query}`, { method: "POST", body: form });
  },
  listSurveyAssets: (surveyId: string) => request<SurveyAsset[]>(`/api/surveys/${surveyId}/assets`),
  deleteSurveyAsset: (surveyId: string, assetId: string) =>
    request<{ deleted: string }>(`/api/surveys/${surveyId}/assets/${assetId}`, { method: "DELETE" }),

  // These queue background jobs (HTTP 202) — poll getJob for progress.
  triggerProcessing: (surveyId: string) => postJson<ProcessingJob>(`/api/surveys/${surveyId}/process`, undefined),
  rebuildMosaic: (surveyId: string) => postJson<ProcessingJob>(`/api/surveys/${surveyId}/mosaic`, undefined),
  makeDetailedMap: (surveyId: string) => postJson<ProcessingJob>(`/api/surveys/${surveyId}/detailed`, undefined),
  /** Staff: make the cropped copies of the maps (again); the full maps stay as they are. */
  cropMaps: (surveyId: string) => postJson<ProcessingJob>(`/api/surveys/${surveyId}/crop`, undefined),
  /** Reads (dryRun) or attaches a GCP file: CSV or OpenDroneMap gcp_list.txt. */
  uploadGcpFile: (surveyId: string, file: File, opts: { rtk: boolean; epsg?: string; dryRun?: boolean }) => {
    const form = new FormData();
    form.append("file", file);
    form.append("rtk", String(opts.rtk));
    if (opts.epsg?.trim()) form.append("epsg", opts.epsg.trim());
    form.append("dry_run", String(!!opts.dryRun));
    return request<GcpFileInfo>(`/api/surveys/${surveyId}/gcp-file`, { method: "POST", body: form });
  },
  checkGcpFile: (file: File, opts: { epsg?: string; fieldId?: string }) => {
    const form = new FormData();
    form.append("file", file);
    if (opts.epsg?.trim()) form.append("epsg", opts.epsg.trim());
    if (opts.fieldId) form.append("field_id", opts.fieldId);
    return request<GcpFileInfo>("/api/surveys/gcp-file/check", { method: "POST", body: form });
  },
  deleteGcpFile: (surveyId: string) =>
    request<{ deleted: boolean; queued: boolean }>(`/api/surveys/${surveyId}/gcp-file`, { method: "DELETE" }),
  getGcpCheck: (surveyId: string) => request<GcpCheck>(`/api/surveys/${surveyId}/gcp-check`),
  getFlightCheck: (surveyId: string) => request<FlightCheck>(`/api/surveys/${surveyId}/flight-check`),

  /** Staff: every processing job running or waiting, recent ones, the queue settings. */
  getQueue: () => request<QueueOverview>("/api/queue"),
  /** Staff: take a job out of the queue before it starts. */
  cancelQueuedJob: (jobId: string) => request<ProcessingJob>(`/api/queue/${jobId}/cancel`, { method: "POST" }),
  recomputeAnalysis: (surveyId: string) => postJson<ProcessingJob>(`/api/analysis/${surveyId}/recompute`, undefined),
  getJob: (surveyId: string) => request<ProcessingJob | null>(`/api/surveys/${surveyId}/job`),

  getSurveyAvailability: (surveyId: string) =>
    request<SurveyAvailability>(`/api/surveys/${surveyId}/availability`),
  getFieldBoundary: (surveyId: string) =>
    request<FieldBoundaryResponse>(`/api/surveys/${surveyId}/field-boundary`),
  listGcps: (surveyId: string) => request<GroundControlPoint[]>(`/api/surveys/${surveyId}/gcps`),

  getAnalysis: (surveyId: string) => request<AnalysisResult>(`/api/analysis/${surveyId}`),
  /** `places`: the field map's Ask AI, which pins the places the answer talks about. */
  askAssistant: (surveyId: string, question: string, places = false) =>
    postJson<AskResponse>(`/api/analysis/${surveyId}/ask`, places ? { question, places } : { question }),
  getDetectors: () => request<DetectorStatus>("/api/analysis/detectors"),
  getKnowledgeTopics: () => request<{ topics: { title: string; sections: string[] }[] }>("/api/analysis/knowledge"),

  imageThumbnailUrl: (surveyId: string, imageId: string) =>
    `/api/surveys/${surveyId}/images/${imageId}/thumbnail`,
  imageFileUrl: (surveyId: string, imageId: string) => `/api/surveys/${surveyId}/images/${imageId}/file`,
  imageDisplayUrl: (surveyId: string, imageId: string) =>
    `/api/surveys/${surveyId}/images/${imageId}/display`,
  frameIndexUrl: (surveyId: string, frameKey: string, index: string) =>
    `/api/surveys/${surveyId}/frames/${encodeURIComponent(frameKey)}/index/${index}`,
  /** OpenDroneMap's PDF report on the detailed map (a download). */
  reportUrl: (surveyId: string) => `/api/surveys/${surveyId}/report`,
  /** Admins: how much of the computer's RAM and GPU memory AgroTwin may use. */
  getLimits: () => request<ResourceLimits>("/api/limits"),
  saveLimits: (ramPercent: number, gpuPercent: number) =>
    request<ResourceLimits>("/api/limits", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ram_percent: ramPercent, gpu_percent: gpuPercent }),
    }),
  /** Staff: the copies of the maps cut along the field outline. */
  listCroppedMaps: (surveyId: string) => request<CroppedMap[]>(`/api/surveys/${surveyId}/cropped`),
  croppedMapUrl: (surveyId: string, filename: string) =>
    `/api/surveys/${surveyId}/cropped/${encodeURIComponent(filename)}`,
  /** A small picture of the copy. With its time, so that a new cut is never shown from the browser's cache. */
  croppedMapPreviewUrl: (surveyId: string, map: CroppedMap) =>
    `/api/surveys/${surveyId}/cropped/${encodeURIComponent(map.filename)}/preview?v=${encodeURIComponent(map.made_at)}`,
  /** All the copies in one ZIP. */
  croppedZipUrl: (surveyId: string) => `/api/surveys/${surveyId}/cropped.zip`,
  // --- Training OP (admins): orthophotos cut into images for labelling and training ---
  listTrainingFlights: () => request<TrainingFlight[]>("/api/training/flights"),
  listTrainingOrthophotos: () => request<TrainingOrthophoto[]>("/api/training/orthophotos"),
  addTrainingOrthophoto: addOrthophoto,
  /** Deletes the server's copy and the images cut from it; `files_left`: other files kept in its folder. */
  deleteTrainingOrthophoto: (id: string) =>
    request<{ files_left: number }>(trainingUrl("orthophotos", id), { method: "DELETE" }),
  /** Takes a band or index away from an added orthophoto; the images cut from it stay. */
  deleteTrainingLayer: (id: string, layer: string) =>
    request<void>(`${trainingUrl("orthophotos", id)}/layers/${encodeURIComponent(layer)}`, { method: "DELETE" }),
  /** NDVI, NDRE or GNDVI, made from the bands of an added orthophoto. */
  makeTrainingIndex: (id: string, index: string, signal?: AbortSignal) =>
    request<TrainingOrthophoto>(`${trainingUrl("orthophotos", id)}/layers/${index}`, { method: "POST", signal }),
  getTrainingSource: (where: TrainingWhere, id: string) => request<TrainingSource>(trainingUrl(where, id)),
  getTrainingLine: (where: TrainingWhere, id: string) => request<TrainingLineOnMap>(`${trainingUrl(where, id)}/line`),
  /** The map the line is drawn on. */
  trainingLinePictureUrl: (where: TrainingWhere, id: string) => `${trainingUrl(where, id)}/line/picture`,
  setTrainingLine: (where: TrainingWhere, id: string, line: { rings: Corner[][] } | { field_id: string }) =>
    request<void>(`${trainingUrl(where, id)}/line`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(line),
    }),
  /** `file`: KML, KMZ or GeoJSON. */
  setTrainingLineFile: (where: TrainingWhere, id: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<void>(`${trainingUrl(where, id)}/line/file`, { method: "POST", body: form });
  },
  forgetTrainingLine: (where: TrainingWhere, id: string) =>
    request<void>(`${trainingUrl(where, id)}/line`, { method: "DELETE" }),
  getTrainingJob: (where: TrainingWhere, id: string) => request<ProcessingJob | null>(`${trainingUrl(where, id)}/job`),
  estimateTraining: (where: TrainingWhere, id: string, options: TrainingOptions) =>
    postJson<TrainingEstimate>(`${trainingUrl(where, id)}/estimate`, options),
  makeTrainingSet: (where: TrainingWhere, id: string, options: TrainingOptions) =>
    postJson<ProcessingJob>(`${trainingUrl(where, id)}/sets`, options),
  deleteTrainingSet: (where: TrainingWhere, id: string, name: string) =>
    request<{ files_left: number }>(`${trainingUrl(where, id)}/sets/${encodeURIComponent(name)}`, { method: "DELETE" }),
  /** `together`: with the sets of the same group, a folder for each. */
  trainingZipUrl: (where: TrainingWhere, id: string, name: string, together = false) =>
    `${trainingUrl(where, id)}/sets/${encodeURIComponent(name)}/download${together ? "?together=true" : ""}`,
  /** `version`: a set deleted and made again keeps its files' names. */
  trainingImageUrl: (where: TrainingWhere, id: string, name: string, file: string, version: string, small = false) =>
    `${trainingUrl(where, id)}/sets/${encodeURIComponent(name)}/images/${encodeURIComponent(file)}?${
      small ? "small=true&" : ""
    }v=${encodeURIComponent(version)}`,

  // --- Training OP: all cut images, AI models, enhancing, maps, labels ---
  listTrainingProjects: () => request<TrainingProject[]>("/api/training/projects"),
  listTrainingModels: () => request<TrainingModelFile[]>("/api/training/models"),
  downloadTrainingModel: (id: string) => request<TrainingModelFile[]>(`/api/training/models/${id}/download`, { method: "POST" }),
  cancelTrainingModel: (id: string) => request<void>(`/api/training/models/${id}/download`, { method: "DELETE" }),
  deleteTrainingModel: (id: string) => request<void>(`/api/training/models/${id}`, { method: "DELETE" }),
  stopTrainingJob: (id: string) => request<void>(`/api/training/jobs/${id}/stop`, { method: "POST" }),
  getImagesJob: (images: TrainingImagesId, kind: "enhance" | "label") =>
    request<TrainingJob | null>(`${imagesUrl(images)}/jobs/${kind}`),
  compareWays,
  /** `values`: of bands and indices also TIFF files with what was measured. */
  enhanceImages: (images: TrainingImagesId, ask: { layers: string[]; method: EnhanceMethod; scale: number; values: boolean }) =>
    postJson<TrainingJob>(`${imagesUrl(images)}/enhance`, ask),
  listTrainingMaps: (images: TrainingImagesId) => request<TrainingMapLayer[]>(`${imagesUrl(images)}/maps`),
  trainingMapTileUrl: (images: TrainingImagesId, map: TrainingMapLayer, zoom: number, column: number, row: number) =>
    `${imagesUrl(images)}/maps/${encodeURIComponent(map.id)}/tiles/${zoom}/${column}/${row}?v=${map.version}`,
  /** For the field's own map: the folder of the tiles and their tilemeta.json. */
  trainingWebTilesUrl: (images: TrainingImagesId, mapId: string) =>
    `${imagesUrl(images)}/maps/${encodeURIComponent(mapId)}/web`,
  /** An image in all its pixels, as a browser can show it. */
  shownImageUrl: ({ where, source_id }: TrainingImagesId, set: TrainingShown, image: string) =>
    `${trainingUrl(where, source_id)}/sets/${encodeURIComponent(set.name)}/images/${encodeURIComponent(
      `${image}.${set.format}`,
    )}?shown=true&v=${encodeURIComponent(set.made_at)}`,

  getLabelsOverview: (images: TrainingImagesId) => request<LabelsOverview>(`${imagesUrl(images)}/labels`),
  getLabels: (images: TrainingImagesId, name: string) =>
    request<ImageLabels>(`${imagesUrl(images)}/labels/images/${encodeURIComponent(name)}`),
  saveLabels,
  /** `was`: the class's name until now; null: a new one. */
  setLabelClasses: (images: TrainingImagesId, classes: (Omit<LabelClass, "shapes"> & { was: string | null })[]) =>
    postJson<LabelsOverview>(`${imagesUrl(images)}/labels/classes`, classes, "PUT"),
  /** Images with labels drawn by hand count as done. */
  finishLabels: (images: TrainingImagesId) =>
    postJson<{ changed: number }>(`${imagesUrl(images)}/labels/finish`, { names: null }),
  /** Removes what the AI drew and nobody has looked at. */
  dropAiLabels: (images: TrainingImagesId) =>
    request<{ changed: number }>(`${imagesUrl(images)}/labels/ai`, { method: "DELETE" }),
  getLabelsOnMap: (images: TrainingImagesId) => request<LabelsOnMap>(`${imagesUrl(images)}/labels/map`),
  importLabels,
  getLabelProgram: (images: TrainingImagesId) => request<LabelProgram>(`${imagesUrl(images)}/labels/x-anylabeling`),
  /** Opens the images and their labels in X-AnyLabeling, on the screen of the computer AgroTwin runs on. */
  openLabelProgram: (images: TrainingImagesId) =>
    request<void>(`${imagesUrl(images)}/labels/x-anylabeling`, { method: "POST" }),
  labelsZipUrl: (images: TrainingImagesId) => `${imagesUrl(images)}/labels/download`,
  datasetZipUrl: (images: TrainingImagesId, set: string, valPercent: number, boxes: boolean) =>
    `${imagesUrl(images)}/dataset?${new URLSearchParams({ set, val_percent: String(valPercent), boxes: String(boxes) })}`,
  /** The plant at these points (1: on it, 0: not part of it), or in the box. */
  outlinePlant: (
    images: TrainingImagesId,
    ask: { name: string; points: [number, number, 0 | 1][]; box: [number, number, number, number] | null; set_name: string },
    signal?: AbortSignal,
  ) =>
    request<PlantOutline>(`${imagesUrl(images)}/outline`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(ask),
      signal,
    }),
  findInImage: (images: TrainingImagesId, name: string, settings: FindSettings) =>
    postJson<LabelShape[]>(`${imagesUrl(images)}/find`, { name, ...settings }),
  labelAllImages: (images: TrainingImagesId, settings: FindSettings) =>
    postJson<TrainingJob>(`${imagesUrl(images)}/label-all`, settings),

  listLearnedModels: () => request<LearnedModel[]>("/api/training/learned"),
  getLearnJob: () => request<TrainingJob | null>("/api/training/learned/job"),
  learnModel: (ask: {
    name: string;
    projects: TrainingImagesId[];
    layer: string;
    method: EnhanceMethod | null;
    scale: number;
    rounds: number;
  }) => postJson<TrainingJob>("/api/training/learned", ask),
  learnedModelUrl: (name: string) => `/api/training/learned/${encodeURIComponent(name)}/download`,
  deleteLearnedModel: (name: string) =>
    request<void>(`/api/training/learned/${encodeURIComponent(name)}`, { method: "DELETE" }),
  assetPreviewUrl: (surveyId: string, assetId: string) => `/api/surveys/${surveyId}/assets/${assetId}/preview`,
};
