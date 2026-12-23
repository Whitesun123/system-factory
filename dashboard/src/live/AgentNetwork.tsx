import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { RotateCcw, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { Dot } from "../components";
import { useRunState } from "../lib/hooks";
import { count, duration, fixed, modeLabel, NONE, words } from "../lib/format";
import type { AgentState, RunState } from "../lib/run";
import { currentState, useStore } from "../store";
import type { Agent, Run } from "../types";
import { bend, EXTENT, layout, type Point } from "./layout";
import { ACTIVITY_NAMES, COLORS, hasWebgl, useRenderBudget } from "./quality";
import { Dust, FrameDriver, LIGHT, Orbit, place, useGlow, type Labels } from "./scene";

const PULSE_SECONDS = 1.9, PULSES = 48, TRAIL = 5;
const KIND_COLORS: Record<string, string> = { task: "#7f93b5", patch: "#4a8cff", review: "#9b6bff", verdict: "#45c4d6", feedback: "#ff8a5c", result: "#3ecf8e" };
const select = (selected: string | null) => useStore.setState({ selected });

export function AgentNetwork({ run }: { run: Run }) {
  const s = useRunState(run)!, budget = useRenderBudget(), selected = useStore((x) => x.selected);
  const labels: Labels = useRef(new Map()), [reset, setReset] = useState(0);
  const chosen = selected ? s.byId.get(selected) : undefined;
  if (!hasWebgl()) return <FlatList state={s} />;
  return (
    <div className="stage" data-testid="agent-network">
      <Canvas frameloop="demand" dpr={budget.dpr} camera={{ fov: 38, near: 0.1, far: 200 }} gl={{ antialias: budget.dpr <= 1.5, powerPreference: "low-power" }} onPointerMissed={() => select(null)}>
        <FrameDriver fps={budget.fps} /><Orbit extent={EXTENT} reset={reset} />
        <Scene run={run} labels={labels} still={budget.still} />
      </Canvas>
      {s.agents.map((a) => (
        <button key={a.agent.id} ref={(el) => { if (el) labels.current.set(a.agent.id, el); else labels.current.delete(a.agent.id); }}
          className={`node-label ${a.activity !== "idle" ? "active" : ""} ${a.reached ? "" : "unreached"}`} aria-pressed={selected === a.agent.id}
          onClick={() => select(selected === a.agent.id ? null : a.agent.id)}>
          {a.agent.name}{a.activity !== "idle" && a.agent.parent && <small>{ACTIVITY_NAMES[a.activity]}</small>}
          {a.outcome === "failed" && <small className="bad">{a.agent.kind === "reviewer" ? "Requests changes" : "Failed"}</small>}
        </button>))}
      <div className="overlay tl"><button className="icon-button glass" aria-label="Reset the view" title="Reset the view" onClick={() => setReset((n) => n + 1)}><RotateCcw size={14} /></button></div>
      {chosen && <Detail a={chosen} state={s} run={run} />}
      <div className="overlay bl legend" aria-label="Message types">
        {([["task", "Task"], ["patch", "Change"], ["review", "Evidence"], ["verdict", "Verdict"], ["feedback", "Feedback"], ["result", "Result"]] as const).map(([k, n]) =>
          <span key={k}><i className="dot" style={{ background: KIND_COLORS[k] }} />{n}</span>)}
      </div>
    </div>);
}

function Scene({ run, labels, still }: { run: Run; labels: Labels; still: boolean }) {
  const group = useRef<THREE.Group>(null), glow = useGlow();
  const places = useMemo(() => layout(run), [run.agents.map((a) => a.id).join()]); // eslint-disable-line react-hooks/exhaustive-deps
  const edges = useEdges(run, places);
  useFrame(({ clock }) => {
    if (group.current) group.current.rotation.y = still ? 0 : Math.sin(clock.elapsedTime * 0.16) * 0.13; // a slow sway shows the depth
  });
  return (
    <group ref={group}>
      <Dust /><ambientLight intensity={0.5} /><directionalLight position={[4, 7, 9]} intensity={1.7} /><pointLight position={[-7, -4, 5]} intensity={90} color="#9b6bff" /><pointLight position={[7, 5, 4]} intensity={60} color="#4a8cff" />
      {run.agents.map((a) => <Node key={a.id} agent={a} at={places.get(a.id)!} run={run} glow={glow} labels={labels} still={still} />)}
      {edges.map((e) => <EdgeLine key={e.key} edge={e} run={run} />)}
      <Pulses run={run} edges={edges} glow={glow} still={still} />
    </group>);
}

interface Edge { key: string; curve: THREE.QuadraticBezierCurve3; hierarchy: boolean }
function useEdges(run: Run, places: Map<string, Point>): Edge[] {
  const pairs = [...new Set([...run.messages.map((m) => `${m.from}|${m.to}`), ...run.agents.filter((a) => a.parent).map((a) => `${a.parent}|${a.id}`)])].join(",");
  return useMemo(() => pairs.split(",").flatMap((key) => {
    const [from, to] = key.split("|"), a = places.get(from!), b = places.get(to!);
    if (!a || !b) return [];
    const hierarchy = !run.messages.some((m) => `${m.from}|${m.to}` === key);
    const control = hierarchy || from === "controller" ? [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2 - 0.5] as Point : bend(a, b);
    return [{ key, hierarchy, curve: new THREE.QuadraticBezierCurve3(new THREE.Vector3(...a), new THREE.Vector3(...control), new THREE.Vector3(...b)) }];
  }), [pairs, places]); // eslint-disable-line react-hooks/exhaustive-deps
}

const SIZE: Partial<Record<Agent["kind"], number>> = { coder: 0.52, reviewer: 0.46, control: 0.36, session: 0.26, test: 0.34, human: 0.4 };
const paint = new THREE.Color(), world = new THREE.Vector3();

function Shape({ kind }: { kind: Agent["kind"] }) {
  if (kind === "reviewer") return <icosahedronGeometry args={[1, 1]} />;
  if (kind === "control") return <octahedronGeometry args={[1.1, 0]} />;
  if (kind === "test") return <boxGeometry args={[1.4, 1.4, 1.4]} />;
  if (kind === "tool") return <cylinderGeometry args={[0.9, 0.9, 1.1, 6]} />;
  if (kind === "human") return <torusGeometry args={[0.8, 0.26, 16, 40]} />;
  return <sphereGeometry args={[1, 32, 24]} />;
}

function Node({ agent, at, run, glow, labels, still }: { agent: Agent; at: Point; run: Run; glow: THREE.Texture; labels: Labels; still: boolean }) {
  const root = useRef<THREE.Group>(null), body = useRef<THREE.Mesh>(null), ring = useRef<THREE.Mesh>(null), halo = useRef<THREE.Sprite>(null);
  const size = (SIZE[agent.kind] ?? 0.33) * (agent.iteration !== null ? 0.62 : 1) * (agent.id === "controller" ? 1.35 : 1);
  const camera = useThree((s) => s.camera), viewport = useThree((s) => s.size);
  useFrame(({ clock }, delta) => {
    if (!root.current || !body.current || !ring.current || !halo.current) return;
    const a = currentState(run).byId.get(agent.id), active = !!a && a.activity !== "idle", ease = still ? 1 : 1 - Math.exp(-delta * 7);
    const target = !a ? 0.0001 : a.reached ? size : size * 0.6;
    root.current.scale.setScalar(THREE.MathUtils.lerp(root.current.scale.x, target, ease));
    const material = body.current.material as THREE.MeshPhysicalMaterial;
    const tone = active ? COLORS[a.activity] : a?.outcome === "failed" ? "#d95757" : a?.outcome === "ok" ? "#5b78ad" : "#343d4d";
    material.color.lerp(paint.set(tone), ease);
    material.emissive.lerp(paint.set(tone), ease);
    const beat = active && !still ? 0.5 + 0.5 * Math.sin(clock.elapsedTime * 3.4) : 0.5;
    material.emissiveIntensity = THREE.MathUtils.lerp(material.emissiveIntensity, active ? 0.6 + beat * 0.5 : 0.16, ease);
    if (!still && active) body.current.rotation.y += delta * 0.8;
    ring.current.visible = active;
    ring.current.rotation.set(1.15, 0, still ? 0 : clock.elapsedTime * 1.6);
    (ring.current.material as THREE.MeshBasicMaterial).color.set(tone);
    const light = halo.current.material;
    light.color.set(tone);
    light.opacity = THREE.MathUtils.lerp(light.opacity, active ? 0.42 + beat * 0.2 : a?.outcome === "failed" ? 0.24 : 0.07, ease);
    root.current.getWorldPosition(world);
    const pixels = (size * viewport.height) / (2 * Math.tan(0.332) * camera.position.distanceTo(world));
    place(labels.current.get(agent.id), world, camera, viewport, pixels * 1.25 + 5);
  });
  return (
    <group ref={root} position={at} scale={0.0001}>
      <mesh ref={body} onClick={(e) => { e.stopPropagation(); select(agent.id); }} onPointerOver={() => { document.body.style.cursor = "pointer"; }} onPointerOut={() => { document.body.style.cursor = ""; }}>
        <Shape kind={agent.kind} />
        <meshPhysicalMaterial color="#3b4454" emissive="#3b4454" emissiveIntensity={0.1} roughness={0.28} metalness={0.15} clearcoat={0.8} clearcoatRoughness={0.25} flatShading={agent.kind === "reviewer" || agent.kind === "control"} />
      </mesh>
      <mesh ref={ring} visible={false}><torusGeometry args={[1.75, 0.035, 8, 72, Math.PI * 1.55]} /><meshBasicMaterial transparent opacity={0.9} /></mesh>
      <sprite ref={halo} scale={6.2}><spriteMaterial map={glow} {...LIGHT} opacity={0} /></sprite>
    </group>);
}

const latest = (state: RunState, key: string) => state.messages.findLast((m) => `${m.from}|${m.to}` === key);

function EdgeLine({ edge, run }: { edge: Edge; run: Run }) {
  const line = useRef<THREE.Mesh>(null), arrow = useRef<THREE.Mesh>(null);
  const tube = useMemo(() => new THREE.TubeGeometry(edge.curve, 28, edge.hierarchy ? 0.009 : 0.017, 6), [edge]);
  useEffect(() => () => tube.dispose(), [tube]);
  const pose = useMemo(() => ({ at: edge.curve.getPoint(0.56), turn: new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), edge.curve.getTangent(0.56)) }), [edge]);
  useFrame(() => {
    if (!line.current || !arrow.current) return;
    const state = currentState(run), message = latest(state, edge.key), to = state.byId.get(edge.key.split("|")[1]!);
    const age = message ? state.at - message.at : Infinity, fresh = age < PULSE_SECONDS * 2 ? 1 - age / (PULSE_SECONDS * 2) : 0;
    const material = line.current.material as THREE.MeshBasicMaterial;
    material.color.set(message ? KIND_COLORS[message.kind] ?? "#7f93b5" : "#51607a");
    material.opacity = message ? 0.3 + fresh * 0.6 : !to ? 0 : edge.hierarchy && to.reached ? 0.3 : 0.12;
    arrow.current.visible = !!message;
    (arrow.current.material as THREE.MeshBasicMaterial).color.copy(material.color);
  });
  return (
    <>
      <mesh ref={line} geometry={tube}><meshBasicMaterial transparent opacity={0.1} depthWrite={false} /></mesh>
      <mesh ref={arrow} position={pose.at} quaternion={pose.turn} visible={false}><coneGeometry args={[0.065, 0.2, 10]} /><meshBasicMaterial /></mesh>
    </>);
}

/** One light per recorded hand-over, travelling from sender to receiver. */
function Pulses({ run, edges, glow, still }: { run: Run; edges: Edge[]; glow: THREE.Texture; still: boolean }) {
  const pool = useRef<(THREE.Sprite | null)[]>([]), curves = useMemo(() => new Map(edges.map((e) => [e.key, e.curve])), [edges]);
  useFrame(() => {
    const state = currentState(run);
    let used = 0;
    if (!still) for (const m of state.messages.slice(-PULSES / TRAIL | 0)) {
      const progress = (state.at - m.at) / PULSE_SECONDS, curve = curves.get(`${m.from}|${m.to}`);
      if (!curve || progress > 1.2) continue;
      for (let i = 0; i < TRAIL; i++) {
        const p = progress - i * 0.045, sprite = pool.current[used];
        if (p < 0 || p > 1 || !sprite) continue;
        used++;
        sprite.visible = true;
        curve.getPoint(p * p * (3 - 2 * p), sprite.position);
        sprite.scale.setScalar(0.85 - i * 0.12);
        sprite.material.color.set(KIND_COLORS[m.kind] ?? "#ffffff");
        sprite.material.opacity = 1 - i * 0.18;
      }
    }
    for (let i = used; i < PULSES; i++) if (pool.current[i]) pool.current[i]!.visible = false;
  });
  return <>{Array.from({ length: PULSES }, (_, i) => (
    <sprite key={i} ref={(el) => { pool.current[i] = el; }} visible={false}><spriteMaterial map={glow} {...LIGHT} /></sprite>))}</>;
}

function Detail({ a, state, run }: { a: AgentState; state: RunState; run: Run }) {
  const review = state.reviews.findLast((r) => r.agent === a.agent.id), sent = state.messages.filter((m) => m.from === a.agent.id), received = state.messages.filter((m) => m.to === a.agent.id);
  const facts: [string, string][] = [
    ["State", a.activity !== "idle" ? ACTIVITY_NAMES[a.activity] : a.reached ? (a.outcome === "failed" ? "Finished with a problem" : a.outcome === "ok" ? "Finished" : "Idle") : "Not started"],
    ["Runs as", { deterministic: "Program code", person: "A person", local_real: "Local model", simulated: "Simulated model", demonstration: "Synthetic" }[a.agent.execution ?? ""] ?? words(a.agent.execution)],
    ...(a.agent.model ? [["Model", a.agent.model] as [string, string]] : []),
    ["Active time", a.reached ? duration(a.seconds) : NONE],
    ...(a.calls ? [["Model calls", String(a.calls)], ["Tokens", count(a.tokens)], ["Tokens per second", fixed(a.tokensPerSecond, 1)]] as [string, string][] : []),
    ["Messages", `${received.length} received · ${sent.length} sent`]];
  return (
    <aside className="overlay tr glass detail scroll" aria-label={`${a.agent.name} details`}>
      <div className="row spread"><strong className="row"><Dot kind={a.activity !== "idle" ? a.activity : a.outcome} />{a.agent.name}</strong><button className="icon-button" aria-label="Close details" onClick={() => select(null)}><X size={14} /></button></div>
      <dl className="facts">{facts.map(([k, v]) => <FactRow key={k} k={k} v={v} />)}</dl>
      {review && <p className="small"><strong>{words(review.verdict)}.</strong> <span className="muted">{review.summary}</span></p>}
      <span className="faint small">{modeLabel(run.mode)}</span>
    </aside>);
}
export const FactRow = ({ k, v }: { k: string; v: string }) => <><dt>{k}</dt><dd className="num">{v}</dd></>;

export function FlatList({ state }: { state: RunState }) {
  return (
    <div className="scroll" style={{ height: "100%", padding: 16 }}>
      <p className="note">3D graphics are not available in this window. The agents are listed instead.</p>
      <ul className="lines" style={{ marginTop: 12 }}>{state.agents.filter((a) => a.reached).map((a) => <li key={a.agent.id}><Dot kind={a.activity !== "idle" ? a.activity : a.outcome} /><span>{a.agent.name}</span><span className="faint">{a.activity !== "idle" ? ACTIVITY_NAMES[a.activity] : duration(a.seconds)}</span></li>)}</ul>
    </div>);
}
