/** One connected network in the shape of a brain, built from a `Shape`. An artistic picture: positions are invented,
 *  only the counts in `Shape` come from a model. Deterministic: the same shape and size give the same arrays. */
import { branchesFrom, connected, type Branch } from "./branches";
import { indexOf, PATHWAYS, REGIONS, type RegionId, type Vec } from "./regions";
import type { Shape } from "./shape";

export const GROUPS = 64;    // streamed pieces light one group each
export const SCALE = 3.1;    // unit space to scene units
const FIBRES = 7, STEPS = 18;
export interface Network {
  count: number; key: string;
  position: Float32Array; normal: Float32Array;
  /** region, group, size (0 hides the neuron), cell (0..1 through the model's layers) */
  traits: Float32Array;
  links: Lines; tracts: Lines;
  /** Between the hemispheres, and the ways of impulses along the links (`path`: region, group, distance from its hub, random). */
  bridges: Lines; branches: Lines;
}
/** Two vertices for each segment. `path`: region at the start, region at the end, position along, random. */
export interface Lines { position: Float32Array; path: Float32Array; group: Float32Array; normal: Float32Array;
  /** The neuron at each vertex, where a line joins two neurons. */ ends: Uint32Array }

export function generator(seed: number): () => number {
  let s = seed | 0;
  return () => { s = (s + 0x6d2b79f5) | 0; let t = Math.imul(s ^ (s >>> 15), 1 | s); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
const lattice = (x: number, y: number, z: number, seed: number) => { let h = Math.imul(x, 374761393) + Math.imul(y, 668265263) + Math.imul(z, 1274126177) + seed; h = Math.imul(h ^ (h >>> 13), 1274126177); return ((h ^ (h >>> 16)) >>> 0) / 2147483648 - 1; };
const smooth = (t: number) => t * t * (3 - 2 * t);
const mix = (a: number, b: number, t: number) => a + (b - a) * t;
/** Smooth noise from -1 to 1. */
export function noise(x: number, y: number, z: number, seed: number): number {
  const X = Math.floor(x), Y = Math.floor(y), Z = Math.floor(z), u = smooth(x - X), v = smooth(y - Y), w = smooth(z - Z);
  const edge = (j: number, k: number) => mix(lattice(X, Y + j, Z + k, seed), lattice(X + 1, Y + j, Z + k, seed), u);
  return mix(mix(edge(0, 0), edge(1, 0), v), mix(edge(0, 1), edge(1, 1), v), w);
}

interface Neuron { p: [number, number, number]; n: [number, number, number]; region: number; crest: number; side: number }
const near = (v: number, at: number, width: number) => Math.exp(-(((v - at) / width) ** 2));

/** A point of a hemisphere's folded surface for a direction, and how high on a fold it lies (0 groove, 1 crest). */
function cortex(d: Vec, side: number, shape: Shape): { p: [number, number, number]; crest: number } {
  const out = d[0] * side, [, y, z] = d;
  const temporal = near(y, -0.42, 0.3) * near(z, 0.22, 0.5) * Math.max(out, 0);
  const width = 0.64 * shape.wide * (1 - 0.16 * Math.max(z, 0) ** 2 - 0.12 * Math.max(-z, 0) ** 2);
  let p: [number, number, number] = [side * (0.075 + width * Math.max(out, 0) + 0.05 * temporal), y > 0 ? y * 0.72 * shape.tall : y * 0.5 - 0.1 * temporal, z * 1.02 - 0.05 * Math.max(y, 0)];
  const twist = shape.family % 13, f = shape.fold, seed = shape.seed;
  const bend = noise(p[0] * 2 + side, p[1] * 2, p[2] * 2 + twist, seed) * 0.55;
  const ridge = Math.abs(noise(p[0] * f + bend + side * 3, p[1] * f * 1.15 + bend, p[2] * f * 1.1 + bend + twist, seed ^ 0x51ed) + 0.35 * noise(p[0] * f * 2.3, p[1] * f * 2.3, p[2] * f * 2.3 + side, seed ^ 0x2f1b));
  // the deep lateral groove above the temporal lobe
  const lateral = out > 0.25 ? near(p[1], -0.06 + 0.2 * -(p[2] - 0.15), 0.035) * (p[2] > -0.35 && p[2] < 0.62 ? 1 : 0) : 0;
  const crest = Math.min(smooth(Math.min(ridge / 0.24, 1)), 1 - lateral), depth = 1 - 0.12 * (1 - crest);
  p = [p[0] * (out > 0.05 ? depth : 1), p[1] * depth, p[2] * depth];
  return { p, crest };
}

function nearestRegion(p: Vec, seed: number): number {
  let best = 0, least = Infinity;
  REGIONS.forEach((r, i) => {
    if (r.id === "human" || r.id === "control") return; // the cerebellum and the core are placed directly
    for (const h of r.hubs) {
      const w = 1 + 0.3 * noise(p[0] * 3 + i * 7, p[1] * 3, p[2] * 3, seed), d = ((p[0] - h[0]) ** 2 + (p[1] - h[1]) ** 2 + (p[2] - h[2]) ** 2) * w;
      if (d < least) { least = d; best = i; }
    }
  });
  return best;
}
const REGION_SEED = 4242; // the workflow map does not depend on the model

function direction(random: () => number): [number, number, number] {
  const u = random() * 2 - 1, turn = random() * Math.PI * 2, flat = Math.sqrt(1 - u * u);
  return [flat * Math.cos(turn), u, flat * Math.sin(turn)];
}
const unit = (v: Vec): [number, number, number] => { const l = Math.hypot(...v) || 1; return [v[0] / l, v[1] / l, v[2] / l]; };

function neurons(shape: Shape, count: number): Neuron[] {
  const random = generator(shape.seed), out: Neuron[] = [], clusters = seeds(shape);
  const n = { stem: Math.round(count * 0.025), core: Math.round(count * 0.05), little: Math.round(count * 0.11), inner: Math.round(count * 0.15) };
  for (let i = 0; i < n.stem; i++) {
    const t = random(), turn = random() * Math.PI * 2, r = 0.085 * Math.sqrt(random()) * (1 - 0.35 * t), d: Vec = [Math.cos(turn), 0, Math.sin(turn)];
    out.push({ p: [d[0] * r, -0.28 - 0.62 * t, -0.2 - 0.2 * t * t + d[2] * r], n: [...d] as [number, number, number], region: 0, crest: 0.6, side: 0 });
  }
  for (let i = 0; i < n.core; i++) {
    const d = direction(random), side = i % 2 ? 1 : -1, r = 0.55 + 0.45 * random();
    out.push({ p: [side * 0.1 + d[0] * 0.11 * r, 0.02 + d[1] * 0.12 * r, d[2] * 0.22 * r], n: d, region: 0, crest: 0.8, side });
  }
  const human = indexOf("human");
  for (let i = 0; i < n.little; i++) {
    const d = direction(random), side = i % 2 ? 1 : -1, rows = 9, y = Math.round((d[1] * 0.5 + 0.5) * rows + (random() - 0.5) * 0.5) / rows * 2 - 1;
    const flat = Math.sqrt(Math.max(1 - y * y, 0)), l = Math.hypot(d[0], d[2]) || 1;
    out.push({ p: [side * 0.23 + (d[0] / l) * flat * 0.31, -0.53 + y * 0.19, -0.6 + (d[2] / l) * flat * 0.27], n: d, region: human, crest: 0.7, side });
  }
  while (out.length < count) {
    const d = direction(random), side = d[0] < 0 === random() < 0.78 ? -1 : 1, { p, crest } = cortex(d, side, shape);
    if (random() > 0.03 + 0.97 * crest ** 1.6) continue; // grooves stay dark
    const inner = out.length < n.stem + n.core + n.little + n.inner;
    if (inner) { const k = 0.3 + 0.6 * random(); p[0] = side * 0.05 + (p[0] - side * 0.05) * k; p[1] *= k; p[2] *= k; }
    else pull(p, clusters);
    slice(p, shape.layers);
    out.push({ p, n: unit([p[0] - side * 0.16, p[1], p[2] * 0.72]), region: nearestRegion(p, REGION_SEED), crest: inner ? 0.35 : crest, side });
  }
  return out;
}

/** One gathering point for each expert of a layer. */
function seeds(shape: Shape): [number, number, number][] {
  const random = generator(shape.seed ^ 0x6b43), out: [number, number, number][] = [];
  while (out.length < shape.experts) { const d = direction(random), side = d[0] < 0 ? -1 : 1, { p, crest } = cortex(d, side, shape); if (crest > 0.5) out.push(p); }
  return out;
}
function pull(p: [number, number, number], to: readonly Vec[]): void {
  let best: Vec | null = null, least = 0.06;
  for (const c of to) { const d = (p[0] - c[0]) ** 2 + (p[1] - c[1]) ** 2 + (p[2] - c[2]) ** 2; if (d < least) { least = d; best = c; } }
  if (!best) return;
  const k = 0.56 * smooth(1 - Math.sqrt(least / 0.06));
  for (const i of [0, 1, 2] as const) p[i] = mix(p[i], best[i], k);
}
/** Neurons gather in as many slices from front to back as the model has layers. */
function slice(p: [number, number, number], layers: number): void {
  const s = (p[2] / 1.05 + 1) / 2 * layers + p[1] * 1.6, middle = Math.floor(s) + 0.5;
  p[2] += ((middle - s) * 0.52 * 2.1) / layers;
}

/** Neighbours in space stay neighbours in the list, so a transition moves each neuron a short way. */
function order(a: Neuron): number {
  let key = 0;
  const q = a.p.map((v) => Math.min(Math.max(Math.floor((v + 1.1) * 14.5), 0), 31));
  for (let bit = 4; bit >= 0; bit--) for (const v of q) key = key * 2 + ((v >> bit) & 1);
  return a.region * 131072 + (a.side > 0 ? 65536 : 0) + key / 2;
}

function grid(points: Neuron[], cell: number): (i: number, reach: number) => number[] {
  const at = (v: number) => Math.floor((v + 2) / cell), key = (x: number, y: number, z: number) => (x * 512 + y) * 512 + z, map = new Map<number, number[]>();
  points.forEach((a, i) => { const k = key(at(a.p[0]), at(a.p[1]), at(a.p[2])), list = map.get(k); if (list) list.push(i); else map.set(k, [i]); });
  return (i, reach) => {
    const [x, y, z] = points[i]!.p, out: number[] = [], [cx, cy, cz] = [at(x), at(y), at(z)];
    for (let a = -reach; a <= reach; a++) for (let b = -reach; b <= reach; b++) for (let c = -reach; c <= reach; c++) { const list = map.get(key(cx + a, cy + b, cz + c)); if (list) out.push(...list); }
    return out;
  };
}

class Segments {
  position: number[] = []; path: number[] = []; group: number[] = []; normal: number[] = []; ends: number[] = [];
  add(a: Vec, b: Vec, from: number, to: number, s0: number, s1: number, seed: number, group: number, n0: Vec, n1: Vec, i?: number, j?: number): void {
    if (i !== undefined && j !== undefined) this.ends.push(i, j);
    this.position.push(a[0] * SCALE, a[1] * SCALE, a[2] * SCALE, b[0] * SCALE, b[1] * SCALE, b[2] * SCALE);
    this.path.push(from, to, s0, seed, from, to, s1, seed); this.group.push(group, group); this.normal.push(...n0, ...n1);
  }
  done(): Lines { return { position: Float32Array.from(this.position), path: Float32Array.from(this.path), group: Float32Array.from(this.group), normal: Float32Array.from(this.normal), ends: Uint32Array.from(this.ends) }; }
}

function shortLinks(list: Neuron[], shown: number, weave: number, groups: number[], random: () => number): Lines {
  const out = new Segments(), around = grid(list, 0.075), seen = new Set<number>(), n = list.length;
  const link = (i: number, j: number) => {
    const key = i < j ? i * n + j : j * n + i, a = list[i]!, b = list[j]!;
    if (i === j || seen.has(key)) return;
    seen.add(key);
    out.add(a.p, b.p, a.region, b.region, 0, 1, random(), groups[i]!, a.n, b.n, i, j);
  };
  const distance = (a: Neuron, b: Neuron) => (a.p[0] - b.p[0]) ** 2 + (a.p[1] - b.p[1]) ** 2 + (a.p[2] - b.p[2]) ** 2;
  const visible = (i: number) => hidden(i) < shown;
  for (let i = 0; i < n; i++) {
    if (!visible(i)) continue;
    const mine = list[i]!, found = around(i, 1).filter((j) => j !== i && visible(j)).map((j) => [distance(mine, list[j]!), j] as const).sort((x, y) => x[0] - y[0]);
    for (const [, j] of found.slice(0, weave)) link(i, j);
    if (found.length > 6 && random() < 0.6) link(i, found[Math.floor(4 + random() * (found.length - 4))]![1]); // a longer branch keeps the patches connected
    if (found.length === 0) { const far = around(i, 3).filter((j) => j !== i && visible(j)); if (far.length) link(i, far.reduce((x, j) => (distance(mine, list[j]!) < distance(mine, list[x]!) ? j : x))); }
  }
  return out.done();
}
/** An even spread of the neurons a narrow model does not show. */
const hidden = (i: number) => (i * 0.61803398875) % 1;

const FACE: Vec = [0, 0, 0]; // tracts run inside: they have no outward side
/** Regions in opposite hemispheres that share work. The two reviewers are independent: no bridge joins them. */
const FACING: readonly (readonly [RegionId, RegionId])[] = [["plan", "plan"], ["test", "test"], ["judge", "judge"], ["talk", "talk"], ["code", "work"]];
function tracts(list: Neuron[], shape: Shape, random: () => number): { tracts: Lines; bridges: Lines } {
  let out = new Segments();
  const byRegion = REGIONS.map((_, i) => list.filter((a) => a.region === i && a.crest > 0.45));
  const pick = (from: Neuron[], close: Vec, spread: number): Neuron => {
    let best = from[0]!, least = Infinity;
    for (let k = 0; k < 24; k++) { const a = from[Math.floor(random() * from.length)]!, d = Math.hypot(a.p[0] - close[0], a.p[1] - close[1], a.p[2] - close[2]) + random() * spread; if (d < least) { least = d; best = a; } }
    return best;
  };
  const bundle = (from: number, a: Vec, to: number, b: Vec, fibres: number, bulge: Vec) => {
    for (let f = 0; f < fibres; f++) {
      const s = pick(byRegion[from]!, a, 0.12).p, e = pick(byRegion[to]!, b, 0.12).p, seed = random(), group = Math.floor(random() * GROUPS);
      const c: Vec = [(s[0] + e[0]) / 2 * 0.62 + bulge[0] + (random() - 0.5) * 0.06, (s[1] + e[1]) / 2 * 0.62 + bulge[1] + (random() - 0.5) * 0.06, (s[2] + e[2]) / 2 * 0.72 + bulge[2] + (random() - 0.5) * 0.06];
      const at = (t: number): Vec => [0, 1, 2].map((i) => (1 - t) ** 2 * s[i]! + 2 * t * (1 - t) * c[i]! + t * t * e[i]!) as unknown as Vec;
      for (let i = 0; i < STEPS; i++) out.add(at(i / STEPS), at((i + 1) / STEPS), from, to, i / STEPS, (i + 1) / STEPS, seed, group, FACE, FACE);
    }
  };
  for (const [from, to] of PATHWAYS) for (const a of REGIONS[indexOf(from)]!.hubs) for (const b of REGIONS[indexOf(to)]!.hubs) bundle(indexOf(from), a, indexOf(to), b, FIBRES, [0, 0.03, 0]);
  // one bundle for each attention head; heads that share a key-value head meet at one place
  const outer = byRegion.flatMap((x, i) => (i === 0 ? [] : x)), meets = Array.from({ length: Math.min(shape.kvHeads, shape.heads) }, () => outer[Math.floor(random() * outer.length)]!);
  for (let h = 0; h < shape.heads; h++) { const a = outer[Math.floor(random() * outer.length)]!, b = meets[h % meets.length]!; bundle(a.region, a.p, b.region, b.p, FIBRES, [0, 0.02, 0]); }
  const inside = out;
  out = new Segments();
  for (const [from, to] of FACING) { // the bridge between the hemispheres: every model has it
    const a = REGIONS[indexOf(from)]!.hubs, b = REGIONS[indexOf(to)]!.hubs;
    bundle(indexOf(from), a[0]!, indexOf(to), b[b.length - 1]!, FIBRES * 4, [0, 0.16, 0]);
  }
  return { tracts: inside.done(), bridges: out.done() };
}

const LEAVES = 72; // branches of one region
function impulses(list: Neuron[], links: Lines, random: () => number): Lines {
  const graph = { points: list.map((a) => a.p), region: list.map((a) => a.region), ends: links.ends }, net = connected(graph), out = new Segments();
  const other: Partial<Record<RegionId, RegionId>> = { "review-a": "review-b", "review-b": "review-a" };
  REGIONS.forEach((r, i) => r.hubs.forEach((hub) => {
    const apart = other[r.id], found: Branch[] = branchesFrom(graph, net, i, hub, LEAVES / r.hubs.length, apart ? indexOf(apart) : -1, GROUPS, random);
    for (const b of found) out.add(list[b.a]!.p, list[b.b]!.p, i, b.group, b.from * SCALE, b.to * SCALE, random(), b.group, list[b.a]!.n, list[b.b]!.n, b.a, b.b);
  }));
  return out.done();
}

export function buildNetwork(shape: Shape, count: number): Network {
  const keyed = neurons(shape, count).map((a) => [order(a), a] as const).sort((x, y) => x[0] - y[0]), list = keyed.map(([, a]) => a);
  const random = generator(shape.seed ^ 0x9e37), groups = list.map(() => Math.floor(random() * GROUPS)), clusters = seeds(shape).filter((_, i) => i < Math.ceil(shape.experts * shape.share));
  const bright = (p: Vec) => clusters.some((c) => (p[0] - c[0]) ** 2 + (p[1] - c[1]) ** 2 + (p[2] - c[2]) ** 2 < 0.004);
  const position = new Float32Array(count * 3), normal = new Float32Array(count * 3), traits = new Float32Array(count * 4);
  list.forEach((a, i) => {
    position.set([a.p[0] * SCALE, a.p[1] * SCALE, a.p[2] * SCALE], i * 3); normal.set(a.n, i * 3);
    const size = (0.45 + 0.75 * a.crest * (0.35 + 0.65 * random() ** 2) + (random() < 0.035 ? 0.9 : 0)) * shape.grain * (bright(a.p) ? 1.35 : 1);
    const layer = Math.min(Math.max((1 - (a.p[2] / 1.05 + 1) / 2), 0), 0.9999); // layers run from front to back
    traits.set([a.region, groups[i]!, hidden(i) < shape.fill ? size : 0, (Math.floor(layer * shape.layers) + random()) / shape.layers], i * 4);
  });
  const links = shortLinks(list, shape.fill, shape.weave, groups, random);
  return { count, key: `${shape.key}:${count}`, position, normal, traits, links, ...tracts(list, shape, random), branches: impulses(list, links, random) };
}

