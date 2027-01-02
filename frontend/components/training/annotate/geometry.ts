/** Corners of labels, in the pixels of the image as it was cut. */
export type Point = [number, number];

export function area(points: Point[]): number {
  let sum = 0;
  for (let i = 0, j = points.length - 1; i < points.length; j = i++)
    sum += (points[j][0] - points[i][0]) * (points[j][1] + points[i][1]);
  return Math.abs(sum / 2);
}

export function contains(points: Point[], [x, y]: Point): boolean {
  let inside = false;
  for (let i = 0, j = points.length - 1; i < points.length; j = i++) {
    const [ax, ay] = points[i];
    const [bx, by] = points[j];
    if (ay > y !== by > y && x < ((bx - ax) * (y - ay)) / (by - ay) + ax) inside = !inside;
  }
  return inside;
}

export function distance([ax, ay]: Point, [bx, by]: Point): number {
  return Math.hypot(ax - bx, ay - by);
}

/** The corner within `reach` of a place, the nearest first; -1: none. */
export function nearestCorner(points: Point[], at: Point, reach: number): number {
  let best = -1;
  let least = reach;
  points.forEach((p, i) => {
    const d = distance(p, at);
    if (d <= least) [best, least] = [i, d];
  });
  return best;
}

/** The side of the outline within `reach`, by the corner it begins at, and the place on it; null: none. */
export function nearestSide(points: Point[], at: Point, reach: number): { after: number; point: Point } | null {
  let best: { after: number; point: Point } | null = null;
  let least = reach;
  points.forEach((a, i) => {
    const b = points[(i + 1) % points.length];
    const [dx, dy] = [b[0] - a[0], b[1] - a[1]];
    const t = Math.min(Math.max(((at[0] - a[0]) * dx + (at[1] - a[1]) * dy) / (dx * dx + dy * dy || 1), 0), 1);
    const point: Point = [a[0] + t * dx, a[1] + t * dy];
    const d = distance(point, at);
    if (d <= least) [best, least] = [{ after: i, point }, d];
  });
  return best;
}

export function boxOf(points: Point[]): [number, number, number, number] {
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

/** The four corners of a box between two opposite ones. */
export function boxCorners([ax, ay]: Point, [bx, by]: Point): Point[] {
  const [l, r] = [Math.min(ax, bx), Math.max(ax, bx)];
  const [t, b] = [Math.min(ay, by), Math.max(ay, by)];
  return [
    [l, t],
    [r, t],
    [r, b],
    [l, b],
  ];
}

/** An outline drawn by hand without the corners that say nothing (Douglas-Peucker). */
export function simplify(points: Point[], off: number): Point[] {
  if (points.length < 4) return points;
  const keep = new Set([0, points.length - 1]);
  const parts: [number, number][] = [[0, points.length - 1]];
  while (parts.length) {
    const [from, to] = parts.pop() as [number, number];
    let far = -1;
    let most = off;
    for (let i = from + 1; i < to; i++) {
      const [a, b, p] = [points[from], points[to], points[i]];
      const length = distance(a, b);
      const d = length
        ? Math.abs((b[0] - a[0]) * (a[1] - p[1]) - (a[0] - p[0]) * (b[1] - a[1])) / length
        : distance(a, p);
      if (d > most) [far, most] = [i, d];
    }
    if (far > 0) {
      keep.add(far);
      parts.push([from, far], [far, to]);
    }
  }
  return points.filter((_, i) => keep.has(i));
}
