import { api, LabelsChanged } from "@/lib/api";
import type { ImageLabels, LabelShape, TrainingImagesId } from "@/lib/types";
import { merge, withoutId, type Shape } from "./shapes";

export type SaveState = { at: "saved" } | { at: "saving" } | { at: "failed"; why: string };

const WAIT_MS = 500; // after the last change

/** Saves the labels of one image a moment after each change, one request after
 * the other. When somebody else or the AI changed them meanwhile, both are kept. */
export class Saver {
  private base: LabelShape[];
  private revision: string;
  private wanted: { shapes: Shape[]; checked: boolean } | null = null;
  private running: Promise<void> | null = null;
  private timer: number | null = null;

  constructor(
    private readonly images: TrainingImagesId,
    readonly name: string,
    start: ImageLabels,
    private readonly tell: {
      state: (state: SaveState) => void;
      saved: (labels: ImageLabels) => void;
      merged: (shapes: Shape[], added: number) => void;
    },
  ) {
    this.base = start.shapes;
    this.revision = start.revision;
  }

  /** These are the labels now. */
  push(shapes: Shape[], checked: boolean) {
    this.wanted = { shapes, checked };
    this.tell.state({ at: "saving" });
    if (this.timer) window.clearTimeout(this.timer);
    this.timer = window.setTimeout(() => this.flush().catch(() => {}), WAIT_MS);
  }

  get pending(): boolean {
    return !!this.wanted || !!this.running;
  }

  /** Saves what is not saved yet. Throws when that is not possible. */
  async flush(): Promise<void> {
    if (this.timer) window.clearTimeout(this.timer);
    this.timer = null;
    while (this.running || this.wanted) {
      if (!this.running) this.running = this.save().finally(() => (this.running = null));
      await this.running;
    }
  }

  private async save() {
    const now = this.wanted;
    if (!now) return;
    this.wanted = null;
    try {
      const shapes = now.shapes.map(withoutId);
      const saved = await api.saveLabels(this.images, this.name, { shapes, checked: now.checked, revision: this.revision });
      this.base = saved.shapes;
      this.revision = saved.revision;
      this.tell.saved(saved);
      if (!this.wanted) this.tell.state({ at: "saved" });
    } catch (err) {
      if (err instanceof LabelsChanged) {
        // what was drawn since goes on top of what is there now
        const mine: { shapes: Shape[]; checked: boolean } = this.wanted ?? now;
        const both = merge(this.base, mine.shapes, err.now.shapes);
        this.base = err.now.shapes;
        this.revision = err.now.revision;
        this.wanted = { shapes: both, checked: mine.checked };
        this.tell.merged(both, Math.max(0, both.length - mine.shapes.length));
        return;
      }
      this.wanted ??= now; // tried again with the next change, or by flush
      this.tell.state({ at: "failed", why: err instanceof Error ? err.message : "Not saved" });
      throw err;
    }
  }
}
