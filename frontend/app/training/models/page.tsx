"use client";

import { ModelFiles } from "@/components/training/ModelFiles";

/** The AI models and programs that are downloaded once, and then run on this computer. */
export default function ModelsPage() {
  return (
    <>
      <p className="max-w-4xl text-sm text-muted-foreground">
        All of these are free. Download each one once, from where its makers offer it. After that they run on this computer: no
        image of yours is sent anywhere. Models you trained yourself are under “Train a model”.
      </p>
      <ModelFiles />
    </>
  );
}
