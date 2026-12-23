/** The ways an impulse can take: from the hub of each region along the network's own connections, branching outward.
 *  They are shortest paths through the links, so a spark never crosses empty space. Nothing here moves by itself. */
import type { Vec } from "./regions";

export interface Branch { a: number; b: number; region: number; from: number; to: number; group: number }
export interface Graph { points: readonly Vec[]; region: readonly number[]; ends: Uint32Array }
export const REACH = 1.65; // in unit space
const NEAREST = 0.4;

function neighbours(count: number, ends: Uint32Array): { start: Uint32Array; to: Uint32Array } {
  const start = new Uint32Array(count + 1), to = new Uint32Array(ends.length);
  for (const v of ends) start[v + 1]!++;
  for (let i = 0; i < count; i++) start[i + 1]! += start[i]!;
  const at = start.slice();
  for (let i = 0; i < ends.length; i += 2) { to[at[ends[i]!]!++] = ends[i + 1]!; to[at[ends[i + 1]!]!++] = ends[i]!; }
  return { start, to };
}

/** The smallest distance first. */
class Heap {
  private keys: number[] = []; private items: number[] = [];
  get size(): number { return this.keys.length; }
  push(key: number, item: number): void {
    let i = this.keys.length;
    for (; i > 0; ) { const up = (i - 1) >> 1; if (this.keys[up]! <= key) break; this.keys[i] = this.keys[up]!; this.items[i] = this.items[up]!; i = up; }
    this.keys[i] = key; this.items[i] = item;
  }
  pop(): [number, number] {
    const out: [number, number] = [this.keys[0]!, this.items[0]!], key = this.keys.pop()!, item = this.items.pop()!, n = this.keys.length;
    if (n) {
      let i = 0;
      for (;;) { let next = i * 2 + 1; if (next >= n) break; if (next + 1 < n && this.keys[next + 1]! < this.keys[next]!) next++; if (this.keys[next]! >= key) break; this.keys[i] = this.keys[next]!; this.items[i] = this.items[next]!; i = next; }
      this.keys[i] = key; this.items[i] = item;
    }
    return out;
  }
}

/** `closed` regions are never entered: impulses of one independent reviewer do not reach the other. */
export function branchesFrom(graph: Graph, net: ReturnType<typeof neighbours>, region: number, hub: Vec, leaves: number, closed: number, groups: number, random: () => number): Branch[] {
  const { points } = graph, apart = (a: Vec, b: Vec) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
  let source = -1, least = Infinity;
  points.forEach((p, i) => { if (graph.region[i] !== region || net.start[i] === net.start[i + 1]) return; const d = apart(p, hub); if (d < least) { least = d; source = i; } });
  if (source < 0) return [];
  const far = new Float64Array(points.length).fill(Infinity), before = new Int32Array(points.length).fill(-1), heap = new Heap(), reached: number[] = [];
  far[source] = 0; heap.push(0, source);
  while (heap.size) {
    const [d, i] = heap.pop();
    if (d > far[i]! || d > REACH) continue;
    if (d > NEAREST) reached.push(i);
    for (let k = net.start[i]!; k < net.start[i + 1]!; k++) {
      const j = net.to[k]!, next = d + apart(points[i]!, points[j]!);
      if (graph.region[j] !== closed && next < far[j]!) { far[j] = next; before[j] = i; heap.push(next, j); }
    }
  }
  const out: Branch[] = [], used = new Set<number>();
  for (let n = 0; n < leaves && reached.length; n++)
    for (let i = reached[Math.floor(random() * reached.length)]!; i !== source && !used.has(i); i = before[i]!) { used.add(i); out.push({ a: before[i]!, b: i, region, from: far[before[i]!]!, to: far[i]!, group: n % groups }); }
  return out;
}
export const connected = (graph: Graph) => neighbours(graph.points.length, graph.ends);
