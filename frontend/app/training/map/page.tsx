"use client";

import { ImagesChooser } from "@/components/training/ImagesChooser";
import { MapCompare } from "@/components/training/MapCompare";

export default function MapPage() {
  return <ImagesChooser>{(images) => <MapCompare images={images} />}</ImagesChooser>;
}
