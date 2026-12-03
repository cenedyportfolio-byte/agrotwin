import type { SurveyAsset } from "@/lib/types";
import { wsenFromPolygon } from "@/lib/geo";
import type { RasterAsset } from "@/components/cesium/SurveyImageryLayer";
import type { VectorOverlay } from "@/components/cesium/VectorLayer";

export type MeshKind = "reality" | "imported" | "terrain";

export interface ViewerAssets {
  orthomosaic: RasterAsset | null;
  /** Source of the orthomosaic shown (photogrammetry_odm | manual_import | direct_georeferencing). */
  orthomosaicSource: string | null;
  /** The quick map, when a detailed (or imported) one is the orthomosaic shown: the viewer's Quick / Detailed switch. */
  orthomosaicQuick: RasterAsset | null;
  /** Source of the NDVI/NDRE/GNDVI shown (photogrammetry_gpu = band orthophotos on the ODM cameras). */
  indexSource: string | null;
  bandGreen: RasterAsset | null;
  bandRed: RasterAsset | null;
  bandRedEdge: RasterAsset | null;
  bandNir: RasterAsset | null;
  /** Colour-infrared composite of the band orthophotos (NIR, Red, Green). */
  falseColor: RasterAsset | null;
  /** NIR band (red) over the photo's green (cyan): coloured fringes wherever the two disagree. */
  alignmentCheck: RasterAsset | null;
  ndvi: RasterAsset | null;
  ndre: RasterAsset | null;
  gndvi: RasterAsset | null;
  dsm: RasterAsset | null;
  vegetationMask: RasterAsset | null;
  meshUrl: string | null;
  meshKind: MeshKind;
  pointCloudUrl: string | null;
  vectorOverlays: VectorOverlay[];
}

// True photogrammetry (OpenDroneMap, and the band orthophotos built on its
// cameras) beats the quick direct-georeferenced products, which beat the
// splat-derived ones, when a survey has several. Manual imports rank with
// photogrammetry: the user chose to bring them in. Same table as the backend
// (app/services/asset_sources.py), so the viewer shows what the analysis measured.
const SOURCE_RANK: Record<string, number> = {
  photogrammetry_odm: 0,
  photogrammetry_gpu: 0,
  manual_import: 0,
  direct_georeferencing: 1,
};
const rank = (a: SurveyAsset) => SOURCE_RANK[a.source] ?? 2;
/** The quick map: each photo placed by its GPS position on flat ground. */
export const QUICK = "direct_georeferencing";

/** Picks, per layer, which of a survey's assets the viewer should load and
 * turns them into the URL/bounds shape the Cesium layers take. */
export function selectViewerAssets(assets: SurveyAsset[] | undefined, previewUrl: (assetId: string) => string): ViewerAssets {
  const list = assets ?? [];
  const best = (pred: (a: SurveyAsset) => boolean) => list.filter(pred).sort((a, b) => rank(a) - rank(b))[0];
  const raster = (type: string) => best((a) => a.asset_type === type && !!a.format?.match(/tiff?$/));
  // A tile pyramid (build_tiles.py) keeps zooming sharp; the flat preview is the fallback.
  // The raster's own (same source): the photo map keeps the quick map's tiles beside the detailed map's.
  const tilesFor = (asset: SurveyAsset) => {
    const xyz = (pred: (a: SurveyAsset) => boolean) => best((a) => a.asset_type === asset.asset_type && a.format === "xyz" && pred(a));
    const own = xyz((a) => a.source === asset.source);
    // older tiles registered under another source; never the detailed map's tiles for the quick map
    return (own ?? (asset.source === QUICK ? undefined : xyz((a) => a.source !== QUICK)))?.public_url ?? null;
  };
  const toRaster = (asset: SurveyAsset | undefined): RasterAsset | null => {
    if (!asset?.bounds_geojson) return null;
    const bounds = wsenFromPolygon(JSON.parse(asset.bounds_geojson));
    if (!bounds) return null;
    return { previewUrl: previewUrl(asset.id), bounds, tilesUrl: tilesFor(asset) };
  };

  // 3D Tilesets: generated under data/field-files/models/<survey>/ (import_odm.py,
  // build_dense.py) or served from a manual import folder by the API.
  const mesh = best((a) => (a.asset_type === "model3d" || a.asset_type === "tileset") && !!a.public_url);
  const meshKind: MeshKind =
    mesh?.source === "photogrammetry_odm" ? "reality" : mesh?.source === "manual_import" ? "imported" : "terrain";
  const pointCloud = best((a) => (a.asset_type === "pointcloud" || a.asset_type === "pointcloud_laz") && !!a.public_url);

  const ortho = raster("orthomosaic");
  // the quick map beside a detailed one, for the Quick / Detailed switch
  const quickOrtho =
    ortho && ortho.source !== QUICK
      ? list.find((a) => a.asset_type === "orthomosaic" && a.source === QUICK && !!a.format?.match(/tiff?$/))
      : undefined;
  const ndvi = raster("ndvi");
  return {
    orthomosaic: toRaster(ortho),
    orthomosaicSource: ortho?.source ?? null,
    orthomosaicQuick: toRaster(quickOrtho),
    indexSource: ndvi?.source ?? null,
    bandGreen: toRaster(raster("band_green")),
    bandRed: toRaster(raster("band_red")),
    bandRedEdge: toRaster(raster("band_red_edge")),
    bandNir: toRaster(raster("band_nir")),
    falseColor: toRaster(raster("false_color")),
    alignmentCheck: toRaster(raster("alignment_check")),
    ndvi: toRaster(ndvi),
    ndre: toRaster(raster("ndre")),
    gndvi: toRaster(raster("gndvi")),
    dsm: toRaster(raster("dsm")),
    vegetationMask: toRaster(raster("vegetation_mask")),
    meshUrl: mesh?.public_url ?? null,
    meshKind,
    pointCloudUrl: pointCloud?.public_url ?? null,
    vectorOverlays: list
      .filter((a) => a.asset_type === "geojson" && !!a.public_url)
      .map((a) => ({ id: a.id, url: a.public_url as string })),
  };
}
