import { useQuery } from "@tanstack/react-query";
import type { RasterAsset } from "@/components/cesium/SurveyImageryLayer";
import { api } from "@/lib/api";
import { enhancedName } from "@/lib/trainingLayers";

export interface EnhancedMap {
  /** Of the set of enhanced images. */
  id: string;
  label: string;
  asset: RasterAsset;
}

/** The maps Training OP made of a flight's enhanced images (admins only). */
export function useEnhancedMaps(surveyId: string | null, isAdmin: boolean): EnhancedMap[] {
  const { data } = useQuery({
    queryKey: ["training-source", "flights", surveyId],
    queryFn: () => api.getTrainingSource("flights", surveyId as string),
    enabled: isAdmin && !!surveyId,
    retry: false, // a flight without a map has nothing to cut
  });
  return (data?.sets ?? [])
    .filter((s) => s.enhanced && s.stitched)
    .map((s) => ({
      id: s.name,
      label: enhancedName(s.options.layer, s.enhanced?.method ?? null, s.enhanced?.scale),
      asset: {
        previewUrl: "",
        bounds: [0, 0, 0, 0], // tilemeta.json says it
        tilesUrl: api.trainingWebTilesUrl({ where: "flights", source_id: surveyId as string, group: s.group }, s.name),
      },
    }));
}
