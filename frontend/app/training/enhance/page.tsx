"use client";

import { Enhance } from "@/components/training/Enhance";
import { ImagesChooser } from "@/components/training/ImagesChooser";

export default function EnhancePage() {
  return <ImagesChooser>{(images) => <Enhance images={images} />}</ImagesChooser>;
}
