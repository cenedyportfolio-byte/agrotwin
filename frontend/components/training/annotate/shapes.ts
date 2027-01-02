import type { LabelShape } from "@/lib/types";
import type { Point } from "./geometry";

/** A label on the page: with a number that stays while it is changed. */
export interface Shape extends LabelShape {
  id: number;
}

let last = 0;
export const withId = (shape: LabelShape): Shape => ({ ...shape, id: ++last });
export const withoutId = ({ label, type, points, ai, score, more }: Shape): LabelShape => ({ label, type, points, ai, score, more });

/** Corners as the server keeps them: inside the image, with two decimals. */
export function corners(points: Point[], size: number): Point[] {
  const put = (v: number) => Math.round(Math.min(Math.max(v, 0), size) * 100) / 100;
  return points.map(([x, y]) => [put(x), put(y)]);
}

/** What the AI found, by how sure it must be: weaker finds go, and come back when
 * less is asked for. Those a person changed stay, those a person deleted are
 * gone. `finds`: all of them; returned without the deleted ones. */
export function bySureness(shapes: Shape[], finds: Shape[], was: number, now: number): { shapes: Shape[]; finds: Shape[] } {
  const there = new Set(shapes.map((s) => s.id));
  const mine = new Set(finds.map((f) => f.id));
  const sure = (s: Shape, least: number) => (s.score ?? 1) >= least;
  const left = finds.filter((f) => there.has(f.id) || !sure(f, was));
  return {
    shapes: [
      ...shapes.filter((s) => !mine.has(s.id) || !s.ai || sure(s, now)),
      ...left.filter((f) => !there.has(f.id) && sure(f, now)),
    ],
    finds: left,
  };
}

const sign = (s: LabelShape) => JSON.stringify([s.label, s.type, s.points]);

/** Somebody else, or the AI, changed the labels while this page did too: what
 * both did. `base`: as both found them. */
export function merge(base: LabelShape[], mine: Shape[], theirs: LabelShape[]): Shape[] {
  const before = new Set(base.map(sign));
  const here = new Set(mine.map(sign));
  const there = new Set(theirs.map(sign));
  const kept = mine.filter((s) => there.has(sign(s)) || !before.has(sign(s))); // without what they took away
  const added = theirs.filter((s) => !here.has(sign(s)) && !before.has(sign(s))); // not what this page took away
  return [...kept, ...added.map(withId)];
}

/** The labels of the image on the screen, with the steps back and forward. */
export interface Drawing {
  shapes: Shape[];
  past: Shape[][];
  future: Shape[][];
  selected: number | null;
}

export type Action =
  | { do: "load"; shapes: Shape[] }
  | { do: "add"; shape: Shape }
  | { do: "change"; id: number; part: Partial<LabelShape>; quiet?: boolean }
  | { do: "remove"; id: number }
  | { do: "set"; shapes: Shape[]; quiet?: boolean }
  | { do: "merge"; shapes: Shape[] }
  | { do: "select"; id: number | null }
  | { do: "undo" }
  | { do: "redo" };

export const EMPTY: Drawing = { shapes: [], past: [], future: [], selected: null };
const STEPS = 100;

export function draw(now: Drawing, action: Action): Drawing {
  const next = (shapes: Shape[], selected = now.selected): Drawing => ({
    shapes,
    past: [...now.past.slice(-STEPS), now.shapes],
    future: [],
    selected,
  });
  const keep = (shapes: Shape[]) => (shapes.some((s) => s.id === now.selected) ? now.selected : null);
  switch (action.do) {
    case "load":
      return { ...EMPTY, shapes: action.shapes };
    case "add":
      return next([...now.shapes, action.shape], action.shape.id);
    case "change": {
      const shapes = now.shapes.map((s) => (s.id === action.id ? { ...s, ...action.part } : s));
      return action.quiet ? { ...now, shapes } : next(shapes);
    }
    case "remove":
      return next(now.shapes.filter((s) => s.id !== action.id), null);
    case "set":
      return action.quiet ? { ...now, shapes: action.shapes, selected: keep(action.shapes) } : next(action.shapes, null);
    case "merge":
      return { ...now, shapes: action.shapes, selected: keep(action.shapes) };
    case "select":
      return { ...now, selected: action.id };
    case "undo": {
      const before = now.past.at(-1);
      if (!before) return now;
      return { shapes: before, past: now.past.slice(0, -1), future: [now.shapes, ...now.future], selected: keep(before) };
    }
    case "redo": {
      const [after, ...rest] = now.future;
      if (!after) return now;
      return { shapes: after, past: [...now.past, now.shapes], future: rest, selected: keep(after) };
    }
  }
}
