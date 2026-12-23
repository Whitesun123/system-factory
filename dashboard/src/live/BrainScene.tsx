/** Draws a `Moment`. It knows nothing about workflows, providers or models beyond that shape. */
import { useFrame, useThree } from "@react-three/fiber";
import { useCallback, useEffect, useMemo, useRef, type RefObject } from "react";
import * as THREE from "three";
import { FLASH_SECONDS } from "../neural/feed";
import { moveAt, RELEASE_SECONDS } from "../neural/lifecycle";
import { momentNow, type Moment } from "../neural/moment";
import { indexOf, REGIONS, type RegionId } from "../neural/regions";
import { request } from "../neural/library";
import { factsOf, shapeOf, type Shape } from "../neural/shape";
import { LINK_F, LINK_V, NEURON_F, NEURON_V, SIGNALS, SPARK_F, SPARK_V } from "../neural/shaders";
import { drawn, orderOf, smooth } from "../neural/motion";
import { GROUPS, SCALE, type Lines, type Network } from "../neural/topology";
import { TONES } from "../neural/tones";
import type { ModelFacts } from "../types";
import { FrameDriver, LIGHT, place, type Labels } from "./scene";

const FADE_IN = 5, CELLS = 1024;
const paint = new THREE.Color(), point = new THREE.Vector3();
const KIND = { burst: 1, travel: 2, sweep: 3 } as const;
export interface Probe { pick: (x: number, y: number) => RegionId | null }
interface Leaving { wiring: Wiring; form: number; since: number }
const LEAVING = 3;
const nothing = () => ({ shown: null, points: null, now: null, old: [], easing: false, adopted: -Infinity, skip: 0 });
export interface FrameCost { frames: number; milliseconds: number; since: number }

const hubs = (side: 0 | 1) => REGIONS.map((r) => new THREE.Vector3(...(r.hubs[side] ?? r.hubs[0])).multiplyScalar(SCALE));
function makeUniforms() {
  return {
    uSignal: { value: Array.from({ length: SIGNALS }, () => new THREE.Vector4()) }, uTone: { value: Array.from({ length: SIGNALS }, () => new THREE.Vector4()) },
    uHold: { value: REGIONS.map(() => new THREE.Vector4(0.4, 0.5, 0.7, 0)) }, uHubA: { value: hubs(0) }, uHubB: { value: hubs(1) },
    uFlash: { value: new Float32Array(GROUPS) }, uPulse: { value: new Float32Array(GROUPS).fill(-1) }, uFlashTone: { value: new THREE.Vector4(0.45, 0.72, 1, 1) }, uFlashRegion: { value: 0 },
    uCells: { value: new THREE.DataTexture(new Float32Array(CELLS), CELLS, 1, THREE.RedFormat, THREE.FloatType) }, uMeasured: { value: 0 },
    uRest: { value: new THREE.Color("#4d6fb0") }, uRest2: { value: new THREE.Color("#7f74c8") }, uGlow: { value: 0.8 }, uFar: { value: 12 }, uMove: { value: 1 }, uScale: { value: 1 } };
}
type Uniforms = ReturnType<typeof makeUniforms>;

function neuronGeometry(n: Network): THREE.BufferGeometry {
  const g = new THREE.BufferGeometry(), set = (name: string, a: Float32Array, size: number) => g.setAttribute(name, new THREE.BufferAttribute(a, size));
  set("position", n.position, 3); set("facingOut", n.normal, 3); set("traits", n.traits, 4);
  set("from", n.position.slice(), 3); set("fromNormal", n.normal.slice(), 3); set("fromSize", Float32Array.from({ length: n.count }, (_, i) => n.traits[i * 4 + 2]!), 1);
  return g;
}
function lineGeometry(l: Lines): THREE.BufferGeometry {
  const g = new THREE.BufferGeometry();
  for (const [name, a, size] of [["position", l.position, 3], ["path", l.path, 4], ["group", l.group, 1], ["facingOut", l.normal, 3]] as const) g.setAttribute(name, new THREE.BufferAttribute(a, size));
  return g;
}
/** One point for every piece of a branch, a pathway or a bridge. */
function sparkGeometry(n: Network): THREE.BufferGeometry {
  const runs = [[n.tracts, 1], [n.bridges, 2], [n.branches, 3]] as const, count = runs.reduce((sum, [l]) => sum + l.group.length / 2, 0), g = new THREE.BufferGeometry();
  const a = new Float32Array(count * 3), b = new Float32Array(count * 3), route = new Float32Array(count * 4), traits = new Float32Array(count * 4);
  let k = 0;
  for (const [l, kind] of runs) for (let i = 0; i < l.group.length; i += 2, k++) {
    a.set(l.position.subarray(i * 3, i * 3 + 3), k * 3); b.set(l.position.subarray(i * 3 + 3, i * 3 + 6), k * 3);
    route.set([l.path[i * 4]!, l.path[i * 4 + 1]!, l.path[i * 4 + 2]!, l.path[i * 4 + 6]!], k * 4); traits.set([kind, l.group[i]!, l.path[i * 4 + 3]!, 0], k * 4);
  }
  for (const [name, array, size] of [["position", a, 3], ["other", b, 3], ["route", route, 4], ["traits", traits, 4]] as const) g.setAttribute(name, new THREE.BufferAttribute(array, size));
  return g;
}
/** The connections of one model. During a transition two of these are on screen. */
class Wiring {
  readonly group = new THREE.Group(); readonly form = { value: 0 }; private dim = { value: 1 }; private parts: { g: THREE.BufferGeometry; m: THREE.ShaderMaterial }[] = []; private sparks: THREE.Points;
  constructor(readonly network: Network, uniforms: Uniforms) {
    for (const [lines, tract] of [[network.links, 0], [network.tracts, 1], [network.bridges, 2], [network.branches, 3]] as const) {
      const g = lineGeometry(lines), m = new THREE.ShaderMaterial({ ...LIGHT, uniforms: { ...uniforms, uTract: { value: tract }, uForm: this.form, uDim: this.dim }, vertexShader: LINK_V, fragmentShader: LINK_F });
      const mesh = new THREE.LineSegments(g, m); mesh.frustumCulled = false; this.group.add(mesh); this.parts.push({ g, m });
    }
    const g = sparkGeometry(network), m = new THREE.ShaderMaterial({ ...LIGHT, uniforms: { ...uniforms, uForm: this.form }, vertexShader: SPARK_V, fragmentShader: SPARK_F });
    this.sparks = new THREE.Points(g, m); this.sparks.frustumCulled = false; this.group.add(this.sparks); this.parts.push({ g, m });
    this.follow(network.position, network);
  }
  /** Let the links run from where the neurons are drawn to where they go, also after the network that made them is gone. */
  follow(from: ArrayLike<number>, to: Network): void {
    const { ends } = this.network.links, g = this.parts[0]!.g, a = new Float32Array(ends.length * 3), b = new Float32Array(ends.length * 3), order = new Float32Array(ends.length);
    ends.forEach((n, i) => { for (let k = 0; k < 3; k++) { a[i * 3 + k] = from[n * 3 + k]!; b[i * 3 + k] = to.position[n * 3 + k]!; } order[i] = orderOf(to.traits[n * 4 + 1]!, to.traits[n * 4 + 3]!); });
    for (const [name, array, size] of [["from", a, 3], ["position", b, 3], ["order", order, 1]] as const) {
      const known = g.getAttribute(name) as THREE.BufferAttribute | undefined; // the same buffer again: nothing is left behind on the GPU
      if (known) { known.array.set(array); known.needsUpdate = true; } else g.setAttribute(name, new THREE.BufferAttribute(array, size));
    }
  }
  /** `impulses`: whether anything can run. Without events the sparks cost no drawing at all. */
  show(form: number, impulses: boolean): void { this.form.value = form; this.group.visible = form > 0.004; this.sparks.visible = impulses; this.group.children[3]!.visible = impulses; }
  dispose(): void { this.group.removeFromParent(); this.parts.forEach(({ g, m }) => { g.dispose(); m.dispose(); }); }
}

/** The two colours of the resting network, by architecture and identity. Activity colours are the same for all. */
export function restColors(shape: Shape): [THREE.Color, THREE.Color] {
  if (shape.key === "none") return [new THREE.Color("#46608f"), new THREE.Color("#6a78a8")];
  const tone = (hue: number, light: number) => new THREE.Color().setHSL(hue / 360, 0.62, hue < 185 ? light - 0.09 : light); // greens look brighter
  return [tone(shape.hue, 0.5), tone(shape.hue2, 0.57)];
}

export function BrainScene({ count, facts, labels, still, fps, touched, probe, cost }: {
  count: number; facts: ModelFacts; labels: Labels; still: boolean; fps: number; touched: RefObject<boolean>; probe: RefObject<Probe | null>; cost: RefObject<FrameCost> }) {
  const root = useRef<THREE.Group>(null), camera = useThree((s) => s.camera), size = useThree((s) => s.size), dpr = useThree((s) => s.viewport.dpr), gl = useThree((s) => s.gl);
  const uniforms = useMemo(makeUniforms, []), neurons = useMemo(() => new THREE.ShaderMaterial({ ...LIGHT, uniforms, vertexShader: NEURON_V, fragmentShader: NEURON_F }), [uniforms]);
  const scene = useRef<{ shown: Network | null; points: THREE.Points | null; now: Wiring | null; old: Leaving[]; easing: boolean; adopted: number; skip: number }>(nothing());

  /** Make `next` the target. Neurons start from where they are drawn now, also in the middle of another change. */
  const adopt = useCallback((next: Network, instantly: boolean) => {
    const s = scene.current, g = neuronGeometry(next), before = s.points?.geometry;
    if (before && !instantly && before.getAttribute("position").count === next.count) {
      const at = (name: string) => before.getAttribute(name).array, to = (name: string) => g.getAttribute(name).array;
      drawn({ from: at("from"), position: at("position"), fromNormal: at("fromNormal"), normal: at("facingOut"), fromSize: at("fromSize"), traits: at("traits") },
        uniforms.uMove.value, { position: to("from"), normal: to("fromNormal"), size: to("fromSize") });
    }
    if (s.points) { s.points.geometry = g; before?.dispose(); }
    else { s.points = new THREE.Points(g, neurons); s.points.frustumCulled = false; root.current?.add(s.points); }
    if (instantly) { s.now?.dispose(); s.old.splice(0).forEach((o) => o.wiring.dispose()); }
    else if (s.now) s.old.push({ wiring: s.now, form: s.now.form.value, since: performance.now() });
    if (s.old.length > LEAVING) s.old.shift()!.wiring.dispose();
    s.now = new Wiring(next, uniforms);
    if (before && !instantly && s.shown?.count === next.count) { const from = g.getAttribute("from").array; s.now.follow(from, next); s.old.forEach((o) => o.wiring.follow(from, next)); }
    root.current?.add(s.now.group);
    s.shown = next;
  }, [neurons, uniforms]);

  useEffect(() => () => { const s = scene.current; s.now?.dispose(); s.old.forEach((o) => o.wiring.dispose()); s.points?.geometry.dispose(); s.points?.removeFromParent(); neurons.dispose(); uniforms.uCells.value.dispose(); scene.current = nothing(); }, [neurons, uniforms]);

  const last = useRef<{ at: number; stage: string; drew: boolean; cells: Moment["cells"] }>({ at: NaN, stage: "", drew: false, cells: null });
  const busy = useCallback(() => {
    const m = momentNow(), stage = `${m.stage.model}|${m.stage.state}|${m.current}|${[...m.holds].map(([r, h]) => r + h.activity).join()}`, s = scene.current;
    const changed = stage !== last.current.stage || (Number.isFinite(last.current.at) && Math.abs(m.at - last.current.at) > 1.5 && m.at < last.current.at) || touched.current;
    const need = changed || (m.frozen ? m.at !== last.current.at : m.moving) || s.easing || !s.shown || m.cells !== last.current.cells;
    const closing = !need && last.current.drew; // one more frame, so that no trace of the last change stays
    if (need || closing) last.current = { at: m.at, stage, drew: need, cells: m.cells };
    touched.current = false;
    return need || closing;
  }, [touched]);

  useEffect(() => { touched.current = true; }, [size, dpr, facts, count, touched]);

  useFrame((_, delta) => {
    const begun = performance.now(), m = momentNow(), s = scene.current, wake = () => { touched.current = true; };
    const shape = shapeOf(m.stage.model, factsOf(facts, m.stage.provider, m.stage.model), m.stage.provider), next = request(shape, count, wake);
    const impulses = !still && m.signals.length + m.flashes.length > 0; // reduced motion: regions light up, nothing travels
    const move = still ? 1 : moveAt(m.stage, m.at);
    if (next && s.shown !== next) {
      adopt(next, still || s.shown === null || s.shown.count !== next.count);
      s.adopted = begun; s.skip = Math.min(move, 0.98);
    }
    const before = m.stage.previous !== null || m.stage.changedAt !== null ? shapeOf(m.stage.previous, factsOf(facts, m.stage.previousProvider, m.stage.previous), m.stage.previousProvider) : null;
    if (before && !still) request(before, count, wake); // ready when a replay goes back
    // the change began while the network was still being built: catch up from what is drawn, without a jump
    const skip = s.skip * (1 - smooth((begun - s.adopted) / 1000 / RELEASE_SECONDS));
    if (next) { uniforms.uMove.value = Math.max((move - skip) / (1 - skip), 0); s.now?.show(still ? m.stage.target : m.stage.form, impulses); } // until then the picture stays as it is
    s.old = s.old.filter((o) => {
      const form = o.form * (1 - smooth((begun - o.since) / 1000 / RELEASE_SECONDS));
      o.wiring.show(form, impulses);
      if (form <= 0.004) o.wiring.dispose();
      return form > 0.004;
    });
    const [a, b] = restColors(shape), ease = still ? 1 : 1 - Math.exp(-Math.min(delta, 0.2) * FADE_IN);
    let left = Math.abs(uniforms.uRest.value.r - a.r) + Math.abs(uniforms.uRest.value.b - a.b) + Math.abs(uniforms.uRest2.value.r - b.r) + Math.abs(uniforms.uRest2.value.b - b.b);
    uniforms.uRest.value.lerp(a, ease); uniforms.uRest2.value.lerp(b, ease);
    const glow = !m.current ? 0.32 : { loaded: 0.66, none: 0.66, unknown: 0.6, requested: 0.5, loading: 0.5, unloading: 0.46, unloaded: 0.36, failed: 0.34, cancelled: 0.36, unavailable: 0.32 }[m.stage.state];
    left += Math.abs(uniforms.uGlow.value - glow);
    uniforms.uGlow.value += (glow - uniforms.uGlow.value) * ease;
    left += light(uniforms, m, ease, still);
    const settled = left <= 0.02;
    s.easing = !settled || s.old.length > 0 || skip > 0;
    if (settled) { uniforms.uRest.value.copy(a); uniforms.uRest2.value.copy(b); uniforms.uGlow.value = glow; } // end exactly at the target
    uniforms.uFar.value = camera.position.length();
    uniforms.uScale.value = size.height * dpr * 1.45;
    REGIONS.forEach((r) => {
      const hub = nearestHub(r.id, camera);
      place(labels.current.get(r.id), point.copy(hub).multiplyScalar(1.12), camera, size, -10);
    });
    cost.current = { frames: cost.current.frames + 1, milliseconds: cost.current.milliseconds + performance.now() - begun, since: cost.current.since };
  });

  useEffect(() => {
    probe.current = { pick: (x, y) => pick(scene.current.shown, camera, gl.domElement, x, y) };
    return () => { probe.current = null; };
  }, [camera, gl, probe]);
  return <><FrameDriver fps={fps} busy={busy} /><group ref={root} /></>;
}

function nearestHub(id: RegionId, camera: THREE.Camera): THREE.Vector3 {
  const i = indexOf(id), a = HUBS_A[i]!, b = HUBS_B[i]!;
  return camera.position.distanceToSquared(a) <= camera.position.distanceToSquared(b) ? a : b;
}
const HUBS_A = hubs(0), HUBS_B = hubs(1);

/** Fill the light uniforms. Returns how far the steady glow still is from its target. */
function light(u: Uniforms, m: Moment, ease: number, still: boolean): number {
  const shown = m.signals.slice(-SIGNALS);
  for (let i = 0; i < SIGNALS; i++) {
    const x = shown[i], slot = u.uSignal.value[i]!;
    if (!x) { slot.set(0, 0, 0, 0); continue; }
    paint.set(TONES[x.signal.tone]);
    slot.set(KIND[x.signal.kind], still ? 0.35 : m.at - x.shownAt, x.signal.from ? indexOf(x.signal.from) : -1, x.signal.region ? indexOf(x.signal.region) : -1);
    u.uTone.value[i]!.set(paint.r, paint.g, paint.b, x.signal.strength);
  }
  let left = 0;
  REGIONS.forEach((r, i) => {
    const h = m.holds.get(r.id), v = u.uHold.value[i]!, target = h ? (h.activity === "waiting" ? 0.45 : h.activity === "person" ? 0.75 : 1) : 0;
    if (h) { paint.set(TONES[h.activity]); v.x += (paint.r - v.x) * ease; v.y += (paint.g - v.y) * ease; v.z += (paint.b - v.z) * ease; }
    left += Math.abs(target - v.w);
    v.w += (target - v.w) * ease;
    if (Math.abs(target - v.w) < 0.004) v.w = target;
  });
  u.uFlash.value.fill(0); u.uPulse.value.fill(-1);
  for (const f of m.flashes) {
    const age = Math.max(m.at - f.at, 0), e = still ? 0.4 : Math.exp(-age * 4) * (1 - age / FLASH_SECONDS);
    for (let k = 0; k < Math.min(f.count, GROUPS); k++) { const g = (f.from + k) * 29 % GROUPS; u.uFlash.value[g] = Math.max(u.uFlash.value[g]!, e * 0.6); if (!still) u.uPulse.value[g] = age; }
    if (f.region) u.uFlashRegion.value = indexOf(f.region);
  }
  const hold = u.uHold.value[u.uFlashRegion.value]!;
  if (hold.w > 0.2) u.uFlashTone.value.set(hold.x * 0.7 + 0.3, hold.y * 0.7 + 0.3, hold.z * 0.7 + 0.3, 1);
  const cells = m.cells?.kind === "experts" ? m.cells.activity : null;
  u.uMeasured.value = cells ? 1 : 0;
  if (cells) {
    const data = u.uCells.value.image.data as Float32Array, top = Math.max(...cells, 1) /* lookups: what is left of an old one stays dim */;
    for (let i = 0; i < CELLS; i++) data[i] = cells[Math.floor((i / CELLS) * cells.length)]! / top;
    u.uCells.value.needsUpdate = true;
  }
  return left;
}

/** The region under the pointer: that of the nearest neuron in front, within a few pixels. */
function pick(n: Network | null, camera: THREE.Camera, canvas: HTMLElement, x: number, y: number): RegionId | null {
  if (!n) return null;
  const box = canvas.getBoundingClientRect(), votes = new Map<number, number>(), reach = 26, middle = camera.position.length();
  for (let i = 0; i < n.count; i += 2) {
    if (n.traits[i * 4 + 2] === 0) continue;
    point.fromArray(n.position, i * 3);
    if (camera.position.distanceTo(point) > middle + 0.4) continue; // behind the middle
    point.project(camera);
    const dx = (point.x * 0.5 + 0.5) * box.width - x, dy = (-point.y * 0.5 + 0.5) * box.height - y, d = Math.hypot(dx, dy);
    if (d < reach) { const r = n.traits[i * 4]!; votes.set(r, (votes.get(r) ?? 0) + 1 - d / reach); }
  }
  let best: number | null = null, most = 0.4;
  for (const [r, v] of votes) if (v > most) { most = v; best = r; }
  return best === null ? null : REGIONS[best]!.id;
}
