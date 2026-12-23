import { Canvas } from "@react-three/fiber";
import { ChevronDown, List, RotateCcw, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type PointerEvent } from "react";
import { clock, count, duration, fixed, gib, NONE } from "../lib/format";
import { useRunState } from "../lib/hooks";
import { inspect, regionName, type Inspection } from "../neural/inspect";
import { STATE_NAMES } from "../neural/lifecycle";
import { draftShown, latestSignals, momentNow, type Moment } from "../neural/moment";
import { REGIONS, type RegionId } from "../neural/regions";
import { factRows, factsOf, type Facts } from "../neural/shape";
import { TONES, type Tone } from "../neural/tones";
import { isReplay, isStale, readingsFor, useStore } from "../store";
import type { Run } from "../types";
import { BrainScene, type FrameCost, type Probe } from "./BrainScene";
import { ACTIVITY_NAMES, hasWebgl, neuronCount, useRenderBudget } from "./quality";
import { Orbit, type Labels } from "./scene";

const VIEW = [-0.6, 0.5, 0.63] as const, HOVER_MS = 70;
const STAGE_TONES: Record<string, Tone> = { loaded: "inference", requested: "loading", loading: "loading", unloading: "waiting", failed: "bad", unavailable: "bad" };

export function NeuralActivity({ run }: { run: Run | null }) {
  const state = useRunState(run), s = useStore.getState(), budget = useRenderBudget(), m = momentNow(s); // re-rendered five times a second; the scene reads its own moment per frame
  const labels: Labels = useRef(new Map()), touched = useRef(true), probe = useRef<Probe | null>(null), cost = useRef<FrameCost>({ frames: 0, milliseconds: 0, since: performance.now() });
  const [reset, setReset] = useState(0), [hovered, setHovered] = useState<{ id: RegionId; x: number; y: number } | null>(null), [pinned, setPinned] = useState<RegionId | null>(null), [list, setList] = useState(false);
  const [box, setBox] = useState<{ w: number; h: number } | null>(null), stage = useRef<HTMLDivElement>(null), lastPick = useRef(0), pressed = useRef<[number, number] | null>(null);
  const moved = useCallback(() => { touched.current = true; }, []);
  useEffect(() => {
    if (!stage.current) return;
    const watch = new ResizeObserver(([e]) => setBox({ w: e!.contentRect.width, h: e!.contentRect.height }));
    watch.observe(stage.current);
    return () => watch.disconnect();
  }, []);
  useEffect(() => { Object.assign(window, { sfActivityCost: cost }); return () => { delete (window as { sfActivityCost?: unknown }).sfActivityCost; }; }, []);

  const demo = s.mode === "demo", facts = demo ? run?.facts ?? [] : s.facts, neurons = neuronCount(s.settings.density, s.settings.quality);
  const talk = s.page.kind === "conversation" && s.page.id ? s.page.id : null, draft = draftShown(s);
  const recent = latestSignals(12, s), context = { run, state, slot: demo ? undefined : readingsFor(s).at(-1)?.slot, draft, recent,
    answer: talk && !demo ? s.talks[talk]?.messages.findLast((x) => x.role === "assistant") : undefined };
  const shown = pinned ?? hovered?.id ?? null, seen = shown ? inspect(shown, m, context) : null;
  const dpr = box ? Math.min(budget.dpr, Math.sqrt(budget.pixels / Math.max(box.w * box.h, 1))) : 1;

  const hover = (e: PointerEvent) => {
    if (e.timeStamp - lastPick.current < HOVER_MS || e.buttons) return;
    lastPick.current = e.timeStamp;
    const at = stage.current!.getBoundingClientRect(), id = probe.current?.pick(e.clientX - at.left, e.clientY - at.top) ?? null;
    setHovered(id ? { id, x: e.clientX - at.left, y: e.clientY - at.top } : null);
  };
  const release = (e: PointerEvent) => { // a click pins, a drag rotates
    const p = pressed.current, at = stage.current!.getBoundingClientRect();
    if (p && Math.hypot(e.clientX - p[0], e.clientY - p[1]) < 4) setPinned(probe.current?.pick(e.clientX - at.left, e.clientY - at.top) ?? null);
    pressed.current = null;
  };
  const webgl = hasWebgl();
  return (
    <div className="stage neural" data-testid="neural-activity" ref={stage} data-model={m.stage.model ?? ""} data-state={m.stage.state} data-impulses={m.signals.length + m.flashes.length}>
      {webgl ? <div className="neural-canvas" onPointerMove={hover} onPointerLeave={() => setHovered(null)} onPointerDown={(e) => { pressed.current = [e.clientX, e.clientY]; }} onPointerUp={release}>
        <Canvas frameloop="demand" dpr={dpr} camera={{ fov: 34, near: 0.1, far: 80 }} gl={{ antialias: false, depth: false, stencil: false, powerPreference: "low-power" }}>
          <Orbit extent={3.15} reset={reset} from={VIEW} onMove={moved} />
          <BrainScene count={neurons} facts={facts} labels={labels} still={budget.still} fps={budget.fps} touched={touched} probe={probe} cost={cost} />
        </Canvas></div> : <p className="note" style={{ margin: "76px 16px 0" }}>3D graphics are not available in this window. The regions are listed instead.</p>}
      {webgl && REGIONS.map((r) => { const h = m.holds.get(r.id); return (
        <span key={r.id} ref={(el) => { if (el) labels.current.set(r.id, el); else labels.current.delete(r.id); }} className={`node-label region ${h ? "active" : ""} ${shown === r.id ? "shown" : ""}`} aria-hidden>
          {regionName(r.id, run)}{h && <small>{r.id === "control" ? "GPU slot in use" : ACTIVITY_NAMES[h.activity]}</small>}</span>); })}
      <ModelCard m={m} facts={factsOf(facts, m.stage.provider, m.stage.model)} simulated={run?.mode === "simulated"} />
      <div className="overlay tr row">
        <button className="icon-button glass" aria-label="Regions" title="Regions" aria-pressed={list} onClick={() => setList(!list)}><List size={14} /></button>
        {webgl && <button className="icon-button glass" aria-label="Reset the view" title="Reset the view" onClick={() => setReset((n) => n + 1)}><RotateCcw size={14} /></button>}
      </div>
      {(list || !webgl) && <ul className="overlay regions glass" aria-label="Regions">{REGIONS.map((r) => { const h = m.holds.get(r.id); return (
        <li key={r.id}><button aria-pressed={pinned === r.id} title={r.covers} onClick={() => setPinned(pinned === r.id ? null : r.id)}><i className="dot" style={{ background: h ? TONES[h.activity] : undefined }} /><span className="grow">{regionName(r.id, run)}</span><small className="faint">{h ? ACTIVITY_NAMES[h.activity] : "Idle"}</small></button></li>); })}</ul>}
      {seen && <Inspector seen={seen} at={pinned || !hovered || !box ? null : { x: hovered.x, y: hovered.y, w: box.w, h: box.h }} close={() => setPinned(null)} />}
      <Footer run={run} m={m} recent={recent.slice(-3)} />
    </div>);
}

function ModelCard({ m, facts, simulated }: { m: Moment; facts: Facts; simulated: boolean }) {
  const [open, setOpen] = useState(false), { stage } = m, rows = factRows(facts), known = rows.filter((r) => r.value !== null).length;
  const brief = [facts.architecture?.value, facts.layers && `${facts.layers.value} layers`, facts.heads && `${facts.heads.value} heads`, facts.experts && `${facts.experts.value} experts`, facts.quantization?.value].filter(Boolean).join(" · ");
  return (
    <section className="overlay tl glass model-card" aria-label="Model shown">
      <div className="row"><i className="dot" style={{ background: TONES[STAGE_TONES[stage.state] ?? "idle"] }} /><strong className="clip" title={stage.provider ? `Provider: ${stage.provider}` : undefined}>{stage.model ?? "No model loaded"}</strong>
        {stage.model && <span role="status" className={`tag ${stage.state === "failed" || stage.state === "unavailable" ? "bad" : ""}`}>{m.current ? "" : "Last known: "}{STATE_NAMES[stage.state]}{stage.percent !== null && stage.state === "loading" ? ` ${fixed(stage.percent)}%` : ""}</span>}</div>
      <p className="faint small">{stage.model === null ? (simulated ? "The answers are simulated. The network has its neutral form." : "The network has its neutral form until a provider confirms a model.")
        : `${stage.provider && m.stage.provider !== "demonstration" ? `${stage.provider}. ` : ""}${stage.source ? `${stage.source[0]!.toUpperCase()}${stage.source.slice(1)}` : "Source not recorded"}${stage.since ? `, ${duration(Math.max(m.at - stage.since, 0))} ago` : ""}`}</p>
      {m.progress && <p className="small num" title={m.progress.source}>{m.progress.stage === "reading" ? `Reading the prompt: ${count(m.progress.prompt_done)} of ${count(m.progress.prompt_tokens)} tokens` : `Generated ${count(m.progress.generated)} tokens${m.progress.tokens_per_second === null ? "" : `, ${fixed(m.progress.tokens_per_second, 1)} per second`}`}</p>}
      {stage.detail && <p className="small warn">{stage.detail}</p>}
      {stage.resident.length > 0 && <p className="faint small">Also confirmed as loaded before: {stage.resident.join(", ")}</p>}
      {stage.model && <>
        <button className="row small muted disclosure" aria-expanded={open} onClick={() => setOpen(!open)}><ChevronDown size={13} style={{ transform: open ? "none" : "rotate(-90deg)" }} /><span className="clip">{brief || "Architecture not reported"}</span></button>
        {open && <div className="scroll structure"><table><thead><tr><th>Reported fact</th><th>Value</th><th>In the picture</th></tr></thead><tbody>{rows.map((r) => (
          <tr key={r.key}><td>{r.name}</td><td className="num" title={r.source ? `Source: ${r.source}` : undefined}>{r.value ?? <span className="faint">Not reported</span>}{r.source && <small className="faint">{r.source}</small>}</td><td className="faint">{r.value === null && r.shapes !== "Shown only" ? "Neutral" : r.shapes}</td></tr>))}</tbody></table>
          <p className="faint small">{known} of {rows.length} facts are reported. The picture is an artistic one: it uses these numbers, but the neurons and their places are invented, not measured.</p></div>}</>}
    </section>);
}

function Inspector({ seen, at, close }: { seen: Inspection; at: { x: number; y: number; w: number; h: number } | null; close: () => void }) {
  const style = at ? { left: at.x > at.w - 330 ? at.x - 318 : at.x + 18, top: Math.max(8, Math.min(at.y + 14, at.h - 292)) } : { right: 12, top: 50 };
  return (
    <aside className={`overlay glass inspector ${at ? "follow" : ""}`} style={style} aria-label={`${seen.title} details`}>
      <div className="row spread"><strong>{seen.title}</strong>{at ? <span className="faint small">{seen.active ? "Active" : "Idle"}</span> : <button className="icon-button" aria-label="Close details" onClick={close}><X size={14} /></button>}</div>
      <dl className="facts">{seen.rows.map(([k, v, missing]) => <div key={k} style={{ display: "contents" }}><dt>{k}</dt><dd className={`num ${missing ? "faint" : ""}`}>{v}</dd></div>)}</dl>
    </aside>);
}

function Footer({ run, m, recent }: { run: Run | null; m: Moment; recent: ReturnType<typeof latestSignals> }) {
  const s = useStore.getState(), replay = isReplay(s, run), r = readingsFor(s).at(-1), g = r?.gpus[0], demo = s.mode === "demo", stale = isStale(s);
  const readings: [string, string][] = replay ? [] : [["GPU", g?.utilization_percent == null ? NONE : `${fixed(g.utilization_percent)}%`], ["VRAM", g?.vram_used_mib == null ? NONE : `${gib(g.vram_used_mib)} of ${gib(g.vram_total_mib)} GiB`], ["Power", g?.power_watts == null ? NONE : `${fixed(g.power_watts)} W`],
    ...(demo ? [] : [["Slot", r?.slot ? (r.slot.state === "generating" ? r.slot.model ?? "In use" : r.slot.state) : NONE], ["Waiting", r?.waiting === undefined ? NONE : String(r.waiting)]] as [string, string][])];
  return (
    <div className="overlay bl neural-foot">
      <ol className="events num" aria-label="Latest events">{recent.length === 0 ? <li className="faint">{m.current ? "No event yet. The network is lit only by events." : "Connection lost. This is the last known picture; nothing in it is current."}</li>
        : recent.map(({ signal: x }) => <li key={x.id} title={x.source} style={{ opacity: m.at - x.at < 4 ? 1 : 0.62 }}><i className="dot" style={{ background: TONES[x.tone] }} /><span className="faint">{demo ? duration(x.at) : clock(x.at)}</span><span className="clip">{x.title}{x.agent && !x.title.includes(x.agent) ? `, ${x.agent}` : ""}</span></li>)}</ol>
      <div className="row wrap small" style={{ gap: "2px 14px" }}>{replay ? <span className="faint">GPU readings are not recorded with workflows</span> : !g && !stale ? <span className="faint">GPU readings unavailable</span> : readings.map(([k, v]) => <span key={k} className={`num ${stale ? "stale" : ""}`}><span className="faint">{k}</span> {v}</span>)}
        {!replay && g && <span className="faint">Readings never light the network</span>}</div>
      <p className="faint small">Light shows workflow and provider events, not neuron activations. {m.cells?.kind === "experts" ? `Gold: expert use measured by the engine (${m.cells.source}).` : "Activity inside the model: not available from this provider."}</p>
    </div>);
}
