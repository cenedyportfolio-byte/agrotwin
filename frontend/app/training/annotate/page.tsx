"use client";

import { Annotate } from "@/components/training/annotate/Annotate";
import { ImagesChooser } from "@/components/training/ImagesChooser";

export default function AnnotatePage() {
  return <ImagesChooser>{(images) => <Annotate images={images} />}</ImagesChooser>;
}
