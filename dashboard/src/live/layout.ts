import type { Run } from "../types";

export type Point = [number, number, number];
/** The revision loop is the ring: coder, tests, reviewers side by side, aggregator, and back to the coder. Preparation
 *  enters at the upper left; the gate and the person leave at the lower left. The controller holds the centre. */
const PLACES: Record<string, Point> = {
  controller: [0, 0.1, -0.3], triage: [-4.7, 0.3, 0.3], requirements: [-4.7, 1.75, 0], planner: [-3.9, 3.05, -0.3],
  workspace: [-2.7, 4.05, 0], reproduce: [-1.2, 4.55, 0.3], coder: [0.35, 2.75, 0.2], tests: [2.95, 0.75, 0.3],
  panel: [2.55, -1.2, -0.4], aggregator: [-2.55, -1.05, 0.2], gate: [-4.2, -2.35, 0], human: [-3.3, -4, 0.4],
  support: [0.35, 2.75, 0.2], "answer-review": [2.95, 0.75, 0.3] };
export const EXTENT = 5.35;

export function layout(run: Run): Map<string, Point> {
  const out = new Map<string, Point>();
  const reviewers = run.agents.filter((a) => a.kind === "reviewer" && a.parent === "panel");
  let extra = 0;
  for (const a of run.agents) {
    const parent = a.iteration !== null && a.parent ? PLACES[a.parent] : undefined;
    if (PLACES[a.id]) out.set(a.id, PLACES[a.id]!);
    else if (reviewers.includes(a)) {
      const i = reviewers.indexOf(a), spread = reviewers.length > 1 ? i / (reviewers.length - 1) : 0.5;
      out.set(a.id, [1.75 - spread * 2.5, -2.95 - 0.35 * spread, 1.1 - spread * 2.2]);
    } else if (parent) out.set(a.id, satellite(a.parent!, parent, a.iteration! - 1));
    else out.set(a.id, [4.6 - (extra++ % 4) * 1.4, -4.6, 0]);
  }
  return out;
}

function satellite(owner: string, [x, y, z]: Point, i: number): Point {
  if (owner === "coder") return [x + 1.3 + (i % 3) * 1.35, y + 1.55 - (i % 3) * 0.42, z - 0.6 * Math.floor(i / 3)];
  return [x + 1.7, y + 0.75 - (i % 4) * 0.95, z - 0.6 * Math.floor(i / 4)];
}

/** A curve that bends away from the centre, so a loop reads as a loop. */
export function bend(a: Point, b: Point): Point {
  const mid: Point = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2 + 0.25];
  const away = Math.hypot(mid[0], mid[1]) || 1, amount = 0.13 * Math.hypot(a[0] - b[0], a[1] - b[1]);
  return [mid[0] + (mid[0] / away) * amount, mid[1] + (mid[1] / away) * amount, mid[2]];
}
