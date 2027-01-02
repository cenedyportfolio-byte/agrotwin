"use client";

import { use, useCallback, useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useDigitalTwinStore } from "@/lib/digitalTwinStore";
import { CesiumToolbar } from "@/components/cesium/CesiumToolbar";
import { LayerControls } from "@/components/cesium/LayerControls";
import { MapControls } from "@/components/cesium/MapControls";
import { DetectionPanel } from "@/components/cesium/DetectionPanel";
import { GcpPanel } from "@/components/cesium/GcpPanel";
import { AskMapPanel, isPhoneLayout } from "@/components/cesium/AskMapPanel";
import { MethodBadge, MockDataBadge } from "@/components/dashboard/StatusPill";
import { groupFrames } from "@/lib/frames";
import { useEnhancedMaps } from "@/lib/enhancedMaps";
import { QUICK, selectViewerAssets } from "@/lib/surveyAssets";
import { useMe } from "@/lib/useMe";
import { isWeedZone } from "@/lib/types";
import { formatArea, HEALTH_EXPLAINER, pct } from "@/lib/farm";
import type { CursorPosition } from "@/components/cesium/CesiumViewer";
import type { SplatStatus } from "@/components/cesium/SplatLayer";
import { ArrowLeft, Bot, Loader2 } from "lucide-react";
import { useProcessingJob } from "@/lib/hooks/useProcessingJob";
import { notifyHost, useHostBridge, useIsEmbedded } from "@/lib/hostBridge";
import type { LayerKey } from "@/lib/digitalTwinStore";
import { NotAvailable } from "@/components/layout/NotAvailable";

const CesiumViewer = dynamic(() => import("@/components/cesium/CesiumViewer"), {
  ssr: false,
  loading: () => (
    <div className="flex h-full w-full items-center justify-center bg-surface text-sm text-muted-foreground">
      Loading Digital Twin viewer…
    </div>
  ),
});

export default function DigitalTwinPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const router = useRouter();
  const searchParams = useSearchParams();

  const { data: field, isError: fieldMissing } = useQuery({ queryKey: ["field", id], queryFn: () => api.getField(id) });
  const { data: surveys } = useQuery({
    queryKey: ["field-surveys", id],
    queryFn: () => api.listFieldSurveys(id),
  });
  const requestedSurvey = searchParams.get("survey");
  const surveyId =
    (requestedSurvey && surveys?.some((s) => s.id === requestedSurvey) ? requestedSurvey : null) ??
    field?.latest_survey_id ??
    null;

  const { data: images } = useQuery({
    queryKey: ["survey-images", surveyId],
    queryFn: () => api.listSurveyImages(surveyId as string),
    enabled: !!surveyId,
  });
  const { data: analysis } = useQuery({
    queryKey: ["analysis", surveyId],
    queryFn: () => api.getAnalysis(surveyId as string),
    enabled: !!surveyId,
    retry: false,
  });
  const { data: assets } = useQuery({
    queryKey: ["survey-assets", surveyId],
    queryFn: () => api.listSurveyAssets(surveyId as string),
    enabled: !!surveyId,
  });
  const { data: gcps } = useQuery({
    queryKey: ["survey-gcps", surveyId],
    queryFn: () => api.listGcps(surveyId as string),
    enabled: !!surveyId,
  });
  // keeps the viewer current while the backend is still building this survey's products
  const { job, active: processing } = useProcessingJob(surveyId);

  const [splat, setSplat] = useState<{ status: SplatStatus; detail?: string }>({ status: "idle" });
  const onSplatStatus = useCallback((status: SplatStatus, detail?: string) => {
    setSplat({ status, detail });
    notifyHost({ type: "SPLAT_STATUS", status, detail });
  }, []);
  const [cursor, setCursor] = useState<CursorPosition | null>(null);
  const [layerError, setLayerError] = useState<string | null>(null);
  const [selectedGcpId, setSelectedGcpId] = useState<string | null>(null);
  const showGcps = useDigitalTwinStore((s) => s.showGcps);

  // Deep link: ?mode=field-map|3d-twin|photorealistic
  const setMode = useDigitalTwinStore((s) => s.setMode);
  const requestedMode = searchParams.get("mode");
  useEffect(() => {
    if (requestedMode === "field-map" || requestedMode === "3d-twin" || requestedMode === "photorealistic") {
      setMode(requestedMode);
    }
  }, [requestedMode, setMode]);

  // Deep link: ?cam=lon,lat,height,heading,pitch (share an exact view)
  const initialCamera = useMemo(() => {
    const v = searchParams.get("cam")?.split(",").map(Number);
    if (!v || v.length !== 5 || v.some((n) => !Number.isFinite(n))) return null;
    const [lon, lat, height, heading, pitch] = v;
    return { lon, lat, height, heading, pitch };
  }, [searchParams]);

  const selectedDetectionId = useDigitalTwinStore((s) => s.selectedDetectionId);
  const setSelectedDetectionId = useDigitalTwinStore((s) => s.setSelectedDetectionId);
  const mode = useDigitalTwinStore((s) => s.mode);
  const advanced = useDigitalTwinStore((s) => s.advanced);
  const mapVersion = useDigitalTwinStore((s) => s.mapVersion);

  // Ask AI on the map: its panel, and the number of pins its answer put on the map
  const [askOpen, setAskOpen] = useState(false);
  const closeAsk = useCallback(() => setAskOpen(false), []);
  const aiPinCount = useDigitalTwinStore((s) => s.aiPlaces.length);
  // On a phone a zone's or target's card opens under the Ask AI sheet, and the
  // sheet over a card: one at a time.
  const selectDetection = useCallback(
    (zoneId: string | null) => {
      setSelectedDetectionId(zoneId);
      if (zoneId && isPhoneLayout()) setAskOpen(false);
    },
    [setSelectedDetectionId]
  );
  const selectGcp = useCallback((gcpId: string | null) => {
    setSelectedGcpId(gcpId);
    if (gcpId && isPhoneLayout()) setAskOpen(false);
  }, []);
  const toggleAsk = () => {
    if (!askOpen && isPhoneLayout()) {
      setSelectedDetectionId(null);
      setSelectedGcpId(null);
    }
    setAskOpen(!askOpen);
  };

  // Native host (the AgroTwin mobile app's WebView). No-ops in a plain browser tab.
  const embedded = useIsEmbedded();
  const hostHandlers = useMemo(
    () => ({
      onSetMode: (m: "field-map" | "3d-twin" | "photorealistic") => setMode(m),
      onFocusZone: (zoneId: string) => setSelectedDetectionId(zoneId),
      onSetLayer: (layer: LayerKey, visible: boolean) => {
        const state = useDigitalTwinStore.getState();
        const stateKey = `show${layer.charAt(0).toUpperCase()}${layer.slice(1)}` as keyof typeof state;
        if (state[stateKey] !== visible) state.toggleLayer(layer);
      },
      onSetAdvanced: (on: boolean) => {
        const state = useDigitalTwinStore.getState();
        if (state.advanced !== on) state.toggleAdvanced();
      },
      onResetView: () => useDigitalTwinStore.getState().requestCamera({ kind: "home" }),
      onFocusPoint: (lat: number, lon: number) => useDigitalTwinStore.getState().requestCamera({ kind: "point", lat, lon }),
      onClearSelection: () => {
        setSelectedDetectionId(null);
        setSelectedGcpId(null);
      },
    }),
    [setMode, setSelectedDetectionId]
  );
  useHostBridge(hostHandlers);

  // Deep link: ?zone=<detection id> opens that zone's panel (used by the mobile app).
  const requestedZone = searchParams.get("zone");
  const detectionCount = analysis?.detections.length ?? 0;
  useEffect(() => {
    if (requestedZone && detectionCount > 0 && analysis?.detections.some((d) => d.id === requestedZone)) {
      setSelectedDetectionId(requestedZone);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requestedZone, detectionCount]);

  const viewerDataReady = !!surveyId && images !== undefined && assets !== undefined;
  useEffect(() => {
    if (viewerDataReady) notifyHost({ type: "VIEWER_READY", surveyId });
  }, [viewerDataReady, surveyId]);
  useEffect(() => {
    notifyHost({ type: "ZONE_SELECTED", zoneId: selectedDetectionId });
  }, [selectedDetectionId]);
  useEffect(() => {
    notifyHost({ type: "MODE_CHANGED", mode });
  }, [mode]);
  useEffect(() => {
    if (layerError) notifyHost({ type: "LAYER_ERROR", message: layerError });
  }, [layerError]);

  const boundary = field?.boundary_geojson ? JSON.parse(field.boundary_geojson) : null;
  // One map point per shutter release — a multispectral frame is 5 files at the same spot.
  const frameAnchors = useMemo(() => groupFrames(images ?? []).map((f) => f.anchor), [images]);
  const detections = analysis?.detections ?? [];
  const selectedZone = detections.find((d) => d.id === selectedDetectionId) ?? null;
  const selectedGcp = (showGcps && gcps?.find((g) => g.id === selectedGcpId)) || null;
  // the app shows a tapped target in its own sheet
  useEffect(() => {
    if (!embedded) return;
    notifyHost({
      type: "GCP_SELECTED",
      gcp: selectedGcp && {
        id: selectedGcp.id,
        name: selectedGcp.name,
        lat: selectedGcp.lat,
        lon: selectedGcp.lon,
        height_m: selectedGcp.height_m ?? null,
        size_m: selectedGcp.size_m ?? null,
        source: selectedGcp.source,
        rtk: !!selectedGcp.rtk,
      },
    });
  }, [embedded, selectedGcp]);

  // Capture geometry from the frames' own gimbal pitch: a nadir-only flight
  // (all ≈ −90°) leaves depth poorly constrained along the viewing rays, so
  // a splat reconstruction looks needly from low angles; oblique passes
  // (35–45° tilt) are what make it hold up from any direction.
  const capture = useMemo(() => {
    const pitches = frameAnchors.map((f) => f.gimbal_pitch_deg).filter((p): p is number => p != null);
    if (pitches.length === 0) return null;
    const oblique = pitches.filter((p) => p > -80).length;
    return { total: pitches.length, oblique, pct: Math.round((100 * oblique) / pitches.length) };
  }, [frameAnchors]);

  const viewerAssets = useMemo(
    () => selectViewerAssets(assets, (assetId) => api.assetPreviewUrl(surveyId as string, assetId)),
    [assets, surveyId]
  );
  // Training OP's maps of enhanced images; ?enhanced=<set> switches one on
  const enhancedMaps = useEnhancedMaps(surveyId, useMe().isAdmin);
  const [enhancedId, setEnhancedId] = useState(searchParams.get("enhanced"));
  const enhancedMap = enhancedMaps.find((m) => m.id === enhancedId) ?? null;
  // the Layers panel's Quick / Detailed switch, when the flight has both photo maps
  const showQuick = mapVersion === "quick" && !!viewerAssets.orthomosaicQuick;
  const photoMap = showQuick ? viewerAssets.orthomosaicQuick : viewerAssets.orthomosaic;
  const photoMapSource = showQuick ? QUICK : viewerAssets.orthomosaicSource;

  if (fieldMissing) {
    return (
      <div className="min-h-dvh bg-background px-4">
        <NotAvailable what="field" />
      </div>
    );
  }

  return (
    // h-dvh: the visible height (100vh is taller than the screen in Safari)
    <div className="relative h-dvh w-full">
      <CesiumViewer
        boundary={boundary}
        centerLat={field?.center_lat ?? null}
        centerLon={field?.center_lon ?? null}
        images={frameAnchors}
        detections={detections}
        orthomosaic={photoMap}
        enhancedMap={enhancedMap?.asset}
        ndvi={viewerAssets.ndvi}
        ndre={viewerAssets.ndre}
        gndvi={viewerAssets.gndvi}
        dsm={viewerAssets.dsm}
        vegetationMask={viewerAssets.vegetationMask}
        bandGreen={viewerAssets.bandGreen}
        bandRed={viewerAssets.bandRed}
        bandRedEdge={viewerAssets.bandRedEdge}
        bandNir={viewerAssets.bandNir}
        falseColor={viewerAssets.falseColor}
        alignmentCheck={viewerAssets.alignmentCheck}
        gcps={gcps}
        meshUrl={viewerAssets.meshUrl}
        meshKind={viewerAssets.meshKind}
        pointCloudUrl={viewerAssets.pointCloudUrl}
        vectorOverlays={viewerAssets.vectorOverlays}
        surveyId={surveyId}
        initialCamera={initialCamera}
        onSelectDetection={selectDetection}
        onSelectGcp={selectGcp}
        selectedGcpId={selectedGcp?.id ?? null}
        onSplatStatus={onSplatStatus}
        onCursor={advanced ? setCursor : undefined}
        onLayerError={setLayerError}
      />

      {/* top bar */}
      <div className="pointer-events-none absolute inset-x-0 top-0 flex flex-wrap items-center justify-between gap-2 z-30 pb-2 pt-[max(0.5rem,env(safe-area-inset-top))] pl-[max(0.5rem,env(safe-area-inset-left))] pr-[max(0.5rem,env(safe-area-inset-right))] sm:pb-4 sm:pt-[max(1rem,env(safe-area-inset-top))] sm:pl-[max(1rem,env(safe-area-inset-left))] sm:pr-[max(1rem,env(safe-area-inset-right))]">
        <div className="pointer-events-auto flex items-center gap-2">
          {!embedded && (
            <Link
              href={`/fields/${id}`}
              aria-label={`Back to ${field?.name ?? "the field"}`}
              className="flex items-center gap-1.5 sm:gap-2 rounded-lg border border-border bg-surface/90 px-2.5 py-1.5 sm:px-3 sm:py-2 text-xs sm:text-sm font-medium shadow-lg backdrop-blur hover:bg-surface-2"
            >
              <ArrowLeft size={15} />
              {/* just the arrow on the smallest phones, so the mode switch fits beside it (it wrapped onto the Layers button) */}
              <span className="hidden min-[380px]:inline max-w-[100px] sm:max-w-none truncate">{field?.name ?? "Field"}</span>
            </Link>
          )}
          {!embedded && surveys && surveys.length > 1 && surveyId && (
            <select
              value={surveyId}
              onChange={(e) => router.replace(`/fields/${id}/digital-twin?survey=${e.target.value}`)}
              className="max-w-[130px] sm:max-w-[240px] rounded-lg border border-border bg-surface/90 px-2 sm:px-3 py-1.5 sm:py-2 text-xs font-medium shadow-lg backdrop-blur outline-none focus:border-brand truncate"
              title="Choose which survey of this field to view"
            >
              {surveys.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          )}
        </div>
        {/* Both host screens (the app's Digital Twin screen and its Field Map fallback)
            already drive mode switching from their own native controls over the
            SET_MODE/MODE_CHANGED bridge messages — this on-page switcher is only
            for the standalone browser. Keeping it while embedded doubled the mode
            control and, being the same width-stretching row, sat directly under
            the host's title chip where it could not be reached. */}
        {!embedded && <CesiumToolbar />}
      </div>

      {/* Ask AI, and zoom in / zoom out / locate — Google Maps style, bottom-right above the status bar */}
      <div
        className={`pointer-events-none absolute right-2 sm:right-4 bottom-14 sm:bottom-20 z-20 mb-[env(safe-area-inset-bottom)] mr-[env(safe-area-inset-right)] flex flex-col items-end gap-2 ${embedded ? "hidden" : ""}`}
      >
        {surveyId && (
          <button
            type="button"
            onClick={toggleAsk}
            aria-expanded={askOpen}
            aria-label="Ask AI about this flight"
            title="Ask AI about this flight: the places in its answers get numbered pins on the map"
            className="pointer-events-auto relative flex h-9 w-9 items-center justify-center gap-1.5 rounded-xl bg-brand text-sm font-medium text-white shadow-lg transition-colors hover:bg-brand-dark sm:h-10 sm:w-auto sm:px-3"
          >
            <Bot size={18} />
            <span className="hidden sm:inline">Ask AI</span>
            {aiPinCount > 0 && (
              <span
                className="absolute -right-1.5 -top-1.5 flex h-5 min-w-5 items-center justify-center rounded-full border-2 border-surface bg-foreground px-1 text-[10px] font-bold leading-none text-background"
                title={`${aiPinCount} place${aiPinCount === 1 ? "" : "s"} pinned on the map`}
              >
                {aiPinCount}
              </span>
            )}
          </button>
        )}
        <MapControls />
      </div>

      {/* layer controls — in the app, its own Layers sheet replaces them (here they sat under the app's title) */}
      <div
        className={`pointer-events-none absolute right-2 sm:right-4 top-14 sm:top-20 z-20 mt-[env(safe-area-inset-top)] mr-[env(safe-area-inset-right)] ${embedded ? "hidden" : ""}`}
      >
        <LayerControls
          hasOrthomosaic={!!viewerAssets.orthomosaic}
          hasNdvi={!!viewerAssets.ndvi}
          hasNdre={!!viewerAssets.ndre}
          hasGndvi={!!viewerAssets.gndvi}
          hasDsm={!!viewerAssets.dsm}
          hasMesh={!!viewerAssets.meshUrl}
          meshKind={viewerAssets.meshKind}
          hasPointCloud={!!viewerAssets.pointCloudUrl}
          hasVectorOverlays={viewerAssets.vectorOverlays.length > 0}
          hasVegetationMask={!!viewerAssets.vegetationMask}
          hasWeedAreas={detections.some((d) => isWeedZone(d.type))}
          weedHint={analysis?.metrics?.rows?.reason}
          hasGcps={(gcps?.length ?? 0) > 0}
          hasBands={!!(viewerAssets.bandGreen && viewerAssets.bandRed && viewerAssets.bandRedEdge && viewerAssets.bandNir)}
          hasFalseColor={!!viewerAssets.falseColor}
          hasAlignmentCheck={!!viewerAssets.alignmentCheck}
          orthomosaicSource={photoMapSource}
          hasQuickMap={!!viewerAssets.orthomosaicQuick}
          indexSource={viewerAssets.indexSource}
          enhancedMaps={enhancedMaps}
          enhancedMap={enhancedMap?.id ?? null}
          onEnhancedMap={setEnhancedId}
        />
      </div>

      {/* detection detail panel — docked at the bottom like the GCP card. The
          app shows zones and targets in its own sheets: these panels would sit
          under its buttons and legend. */}
      {selectedZone && !embedded && (
        <div className="pointer-events-none absolute inset-x-2 bottom-12 z-20 mb-[env(safe-area-inset-bottom)] sm:left-auto sm:right-4 sm:bottom-16">
          <DetectionPanel zone={selectedZone} field={field ?? null} onClose={() => setSelectedDetectionId(null)} />
        </div>
      )}

      {/* ground control target: its coordinates (no cursor readout on a phone).
          Docked at the bottom: mid-screen on a phone it would cover the target
          just tapped, and on the right under the layer list it would cover the
          list's lower rows (much longer in Advanced View). */}
      {selectedGcp && !embedded && (
        <div className="pointer-events-none absolute inset-x-2 bottom-12 z-20 mb-[env(safe-area-inset-bottom)] sm:left-auto sm:right-4 sm:bottom-16">
          <GcpPanel gcp={selectedGcp} onClose={() => setSelectedGcpId(null)} />
        </div>
      )}

      {/* Ask AI on the map: a panel on the left, a sheet at the bottom on a phone.
          One per flight (key), so another flight starts a new chat without pins. */}
      {surveyId && !embedded && (
        <AskMapPanel
          key={surveyId}
          surveyId={surveyId}
          surveyName={surveys?.find((s) => s.id === surveyId)?.name}
          open={askOpen}
          onClose={closeAsk}
        />
      )}

      {/* transient notices — in the app, under its title and mode bar: the
          bottom of the screen holds its buttons and legend */}
      <div
        className={`pointer-events-none absolute inset-x-0 flex flex-col items-center gap-2 px-4 ${
          embedded ? "top-40" : "bottom-20 sm:bottom-24 mb-[env(safe-area-inset-bottom)]"
        } ${askOpen && !embedded ? "sm:pl-[412px]" : ""}`}
      >
        {processing && job && (
          <div className="pointer-events-auto flex items-center gap-2 rounded-lg border border-border bg-surface/95 px-3 py-2 text-xs shadow-lg backdrop-blur">
            <Loader2 size={13} className="animate-spin text-attention" />
            {job.steps.find((s) => s.key === job.current_step)?.label ?? "Processing"}… layers update automatically when it finishes
          </div>
        )}
        {layerError && (
          <div className="pointer-events-auto rounded-lg border border-problem/40 bg-surface/95 px-3 py-2 text-xs text-problem shadow-lg backdrop-blur">
            {layerError}
          </div>
        )}
        {surveyId && !processing && !viewerAssets.orthomosaic && frameAnchors.length > 0 && mode === "field-map" && (
          <div className="pointer-events-auto rounded-lg border border-border bg-surface/95 px-3 py-2 text-xs text-muted-foreground shadow-lg backdrop-blur text-center">
            {embedded ? (
              "No field map yet — showing where the photos were taken."
            ) : (
              <>
                No continuous field map yet — showing the survey&apos;s photo positions. Run processing or import an
                orthomosaic from the{" "}
                <Link href={`/surveys/${surveyId}`} className="text-brand hover:underline">
                  survey page
                </Link>
                .
              </>
            )}
          </div>
        )}
        {/* the app shows its own photorealistic status */}
        {mode === "photorealistic" && splat.status !== "loaded" && !embedded && (
          <div className="pointer-events-auto rounded-lg border border-attention/40 bg-surface/95 px-3 sm:px-4 py-2 text-xs text-attention shadow-lg backdrop-blur text-center">
            {splat.status === "loading" && "Loading Gaussian-splat reconstruction…"}
            {splat.status === "missing" &&
              "No photorealistic reconstruction exists for this survey yet — run backend/scripts/build_splats.py (GPU, hours) to build one from its frames."}
            {splat.status === "error" && `Could not load the reconstruction: ${splat.detail}`}
            {splat.status === "idle" && "Preparing…"}
          </div>
        )}
        {mode === "photorealistic" && splat.status === "loaded" && !embedded && (
          <div className="rounded-lg border border-border bg-surface/90 px-3 py-1.5 text-[11px] text-muted-foreground shadow backdrop-blur text-center">
            Gaussian splats reconstructed from this survey&apos;s frames (SfM + 3DGS), geo-aligned to the RTK camera positions
            {capture && capture.oblique === 0 && (
              <span className="block text-attention">
                Nadir-only capture ({capture.total} frames at −90°): looks best from above. Add oblique passes (gimbal 35–45°,
                cross-hatch or orbit) to the next flight for a view that holds up from any angle.
              </span>
            )}
            {capture && capture.oblique > 0 && (
              <span className="block">
                {capture.oblique} of {capture.total} frames oblique ({capture.pct}%)
              </span>
            )}
          </div>
        )}
      </div>

      {/* bottom status bar — in the app the legend carries the shares */}
      <div
        className={`pointer-events-none absolute inset-x-0 bottom-0 flex flex-wrap items-center justify-between gap-2 border-t border-border bg-surface/90 px-3 pt-2 pb-[max(0.5rem,env(safe-area-inset-bottom))] sm:px-6 sm:pt-3 sm:pb-[max(0.75rem,env(safe-area-inset-bottom))] backdrop-blur z-30 ${
          embedded ? "hidden" : ""
        }`}
      >
        <div className="flex flex-wrap items-center gap-2 sm:gap-4 text-[11px] sm:text-xs">
          {analysis && (
            <>
              <span title={HEALTH_EXPLAINER}>🟢 {pct(analysis.analysis_summary.healthy_area_percent)} healthy</span>
              <span title={HEALTH_EXPLAINER}>🟡 {pct(analysis.analysis_summary.attention_area_percent)} attention</span>
              <span title={HEALTH_EXPLAINER}>🔴 {pct(analysis.analysis_summary.problem_area_percent)} problem</span>
              <span className="hidden sm:inline">
                <MethodBadge method={analysis.method} />
              </span>
              {analysis.is_mock && <MockDataBadge />}
            </>
          )}
          {!analysis && surveyId && !processing && (
            <span className="text-muted-foreground">Crop health not measured for this flight yet</span>
          )}
        </div>
        <div className="flex items-center gap-3 text-[11px] sm:text-xs text-muted-foreground">
          {advanced && cursor && (
            <span className="font-mono tabular-nums hidden sm:inline" title="Cursor position (WGS84) and terrain height">
              {cursor.lat.toFixed(6)}, {cursor.lon.toFixed(6)}
              {cursor.height != null && ` · ${cursor.height.toFixed(1)} m`}
            </span>
          )}
          <span className="hidden sm:inline">
            {photoMapSource && (
              <span title="The quick map places each photo by its GPS position; the detailed map is rebuilt in 3D from all of them and lines up to the inch">
                {photoMapSource === QUICK ? "Quick map" : "Detailed map"} ·{" "}
              </span>
            )}
            {images ? `${frameAnchors.length} photos` : ""} {field?.area_hectares != null && `· ${formatArea(field.area_hectares)}`}
          </span>
        </div>
      </div>
    </div>
  );
}
