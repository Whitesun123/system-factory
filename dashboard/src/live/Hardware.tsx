import { useMemo, useState, type PointerEvent } from "react";
import { useRunState, useTick } from "../lib/hooks";
import { clock, count, duration, fixed, gib, NONE, words } from "../lib/format";
import { lastCall, number, text } from "../lib/run";
import { isReplay, isStale, now, readingsFor, useStore } from "../store";
import type { Reading, Run } from "../types";

const LIVE_WINDOW = 180, DEMO_WINDOW = 74; // seconds shown
type Pick = (r: Reading) => number | null;
const METRICS: { name: string; unit: string; digits: number; pick: Pick; max: (r: Reading) => number | null; of?: Pick; show?: (n: number | null) => string }[] = [
  { name: "GPU use", unit: "%", digits: 0, pick: (r) => r.gpus[0]?.utilization_percent ?? null, max: () => 100 },
  { name: "GPU memory used", unit: "GiB", digits: 1, pick: (r) => r.gpus[0]?.vram_used_mib ?? null, max: (r) => r.gpus[0]?.vram_total_mib ?? null, of: (r) => r.gpus[0]?.vram_total_mib ?? null, show: gib },
  { name: "GPU temperature", unit: "°C", digits: 0, pick: (r) => r.gpus[0]?.temperature_c ?? null, max: () => 100 },
  { name: "GPU power", unit: "W", digits: 0, pick: (r) => r.gpus[0]?.power_watts ?? null, max: (r) => r.gpus[0]?.power_limit_watts ?? null, of: (r) => r.gpus[0]?.power_limit_watts ?? null },
  { name: "Processor use", unit: "%", digits: 0, pick: (r) => r.cpu_percent, max: () => 100 },
  { name: "System memory used", unit: "GiB", digits: 1, pick: (r) => (r.ram_total_mib === null || r.ram_available_mib === null ? null : r.ram_total_mib - r.ram_available_mib), max: (r) => r.ram_total_mib, of: (r) => r.ram_total_mib, show: gib }];

export function Hardware({ run }: { run: Run | null }) {
  useTick(1000);
  const s = useStore(), state = useRunState(run), readings = readingsFor(s), latest = readings.at(-1), stale = isStale(s);
  const [table, setTable] = useState(false), demo = s.mode === "demo", replay = isReplay(s, run);
  const call = state ? lastCall(state) : null, d = call?.detail ?? {};
  const chat = s.page.kind === "conversation" && s.page.id && !demo && !replay ? s.talks[s.page.id]?.messages.findLast((m) => m.role === "assistant" && m.status === "complete") : undefined;
  const free = latest?.gpus[0]?.vram_free_mib, limit = number(d.context_limit), input = number(d.input_tokens);
  const slot = demo ? (state?.agents.some((a) => ["inference", "reviewing", "loading"].includes(a.activity)) ? { state: "in use", model: text(state?.agents.find((a) => ["inference", "reviewing", "loading"].includes(a.activity))?.current?.detail.model) } : { state: "free", model: null }) : latest?.slot;
  const waiting = demo ? state?.agents.filter((a) => a.activity === "waiting").length : latest?.waiting;
  return (
    <div className="hardware scroll" data-testid="hardware">
      <div className="row spread wrap small"><span className="muted clip">{latest?.gpus[0]?.name ?? (latest ? "No NVIDIA GPU readings. The application works without them." : "No readings yet")}</span>
        <span className="row">{stale && latest && <span className="warn">Last reading {duration(now() - latest.at)} ago</span>}<button className="button quiet" style={{ height: 24 }} aria-pressed={table} onClick={() => setTable(!table)}>{table ? "Charts" : "Table"}</button></span></div>
      {replay && <p className="note">Hardware readings are not recorded with workflows. These are this computer's readings now, not part of the replay.</p>}
      {table ? <ReadingTable readings={readings} demo={demo} /> : <div className={`tiles ${stale ? "stale" : ""}`}>{METRICS.map((m) => {
        const value = latest ? m.pick(latest) : null, whole = latest && m.of ? m.of(latest) : null, show = m.show ?? ((n: number | null) => fixed(n, m.digits));
        return (
          <section className="tile" key={m.name}><h3>{m.name}</h3>
            <div className="value num">{value === null ? <span className="none">Unavailable</span> : <>{show(value)} <small>{whole !== null ? `of ${show(whole)} ` : ""}{m.unit}</small></>}</div>
            <Chart readings={readings} pick={m.pick} max={latest ? m.max(latest) : null} label={(n) => `${show(n)} ${m.unit}`} end={demo ? s.playback?.at ?? 0 : now()} demo={demo} name={m.name} /></section>);
      })}</div>}
      <dl className="stats">
        <Stat k="GPU slot" v={words(slot?.state)} title="Local models generate one at a time on this computer" />
        <Stat k="Model in the slot" v={slot?.model ?? NONE} />
        <Stat k="Waiting requests" v={count(waiting)} />
        <Stat k="GPU memory free" v={free == null ? "Unavailable" : `${gib(free)} GiB`} />
      </dl>
      {slot?.state === "uncertain" && <p className="note warn">A request was stopped or lost, and the model server may still be working on it. No new model call starts until this is cleared. Check that the server is idle, then run <code>python -m systemfactory device release</code>.</p>}
      <h3 className="small muted" style={{ fontWeight: 500 }}>{chat ? "Last chat answer" : `Last model call${replay ? " at this moment" : ""}`}</h3>
      <dl className="stats">
        <Stat k="Model" v={chat ? chat.model ?? NONE : text(d.served_model) ?? text(d.model) ?? NONE} />
        <Stat k="Tokens per second" v={chat ? "Not measured" : fixed(number(d.tokens_per_second), 1)} title="Output tokens divided by the generation time the provider reported" />
        <Stat k="Time to first token" v={chat ? duration(chat.first_token_seconds) : duration(number(d.first_token_seconds))} title="Measured for streamed chat. Workflow calls are not streamed." />
        <Stat k="Context used" v={chat ? count(chat.input_tokens) : input === null ? NONE : limit ? `${count(input)} of ${count(limit)}` : count(input)} />
        <Stat k="Loading time" v={chat ? NONE : duration(number(d.load_seconds))} />
      </dl>
    </div>);
}
const Stat = ({ k, v, title }: { k: string; v: string; title?: string }) => <div title={title}><dt>{k}</dt><dd className="num">{v}</dd></div>;

/** Lines through consecutive readings; a missing or late reading leaves a gap. */
export function paths(points: { x: number; y: number | null; at: number }[], gap: number): string[] {
  const out: string[] = [];
  let open = "", last = -Infinity;
  for (const p of points) {
    if (p.y === null || p.at - last > gap) { if (open) out.push(open); open = ""; }
    if (p.y !== null) { open += `${open ? "L" : "M"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`; last = p.at; }
  }
  return open ? [...out, open] : out;
}

function Chart({ readings, pick, max, label, end, demo, name }: { readings: Reading[]; pick: Pick; max: number | null; label: (n: number) => string; end: number; demo: boolean; name: string }) {
  const WINDOW = demo ? DEMO_WINDOW : LIVE_WINDOW, [hover, setHover] = useState<number | null>(null);
  const seen = readings.filter((r) => r.at >= end - WINDOW), top = max ?? Math.max(1, ...seen.map((r) => pick(r) ?? 0));
  const points = useMemo(() => seen.map((r) => ({ at: r.at, value: pick(r), x: ((r.at - end + WINDOW) / WINDOW) * 300, y: pick(r) === null ? null : 52 - Math.min(pick(r)! / top, 1) * 48 })), [seen.at(-1)?.at, seen.length, end, top]); // eslint-disable-line react-hooks/exhaustive-deps
  const lines = paths(points, 10), move = (e: PointerEvent<HTMLDivElement>) => { const box = e.currentTarget.getBoundingClientRect(); setHover(((e.clientX - box.left) / box.width) * 300); };
  const near = hover === null ? null : points.filter((p) => p.y !== null).reduce<(typeof points)[number] | null>((a, b) => (!a || Math.abs(b.x - hover) < Math.abs(a.x - hover) ? b : a), null);
  return (
    <div className="chart" onPointerMove={move} onPointerLeave={() => setHover(null)} role="img" aria-label={`${name}, last ${duration(WINDOW)}`}>
      <svg viewBox="0 0 300 54" preserveAspectRatio="none"><path d="M0 53H300" stroke="var(--line)" vectorEffect="non-scaling-stroke" />
        {lines.map((d, i) => { const first = /^M(\S+)/.exec(d)![1], last = /[ML](\S+) \S+$/.exec(d)![1]; return <g key={i}><path d={`${d}L${last} 53L${first} 53Z`} fill="var(--accent)" opacity={0.12} /><path d={d} fill="none" stroke="var(--accent)" strokeWidth={2} strokeLinejoin="round" vectorEffect="non-scaling-stroke" /></g>; })}
        {near && <path d={`M${near.x} 0V53`} stroke="var(--faint)" vectorEffect="non-scaling-stroke" />}</svg>
      {near && <span className="tip num" style={{ left: `${Math.min(Math.max(near.x / 3, 18), 82)}%` }}>{label(near.value!)} · {demo ? duration(near.at) : clock(near.at)}</span>}
    </div>);
}

function ReadingTable({ readings, demo }: { readings: Reading[]; demo: boolean }) {
  return (
    <div className="table-wrap scroll" style={{ maxHeight: 420 }}><table className="table num small"><thead><tr><th>Time</th>{METRICS.map((m) => <th key={m.name}>{m.name}, {m.unit}</th>)}</tr></thead>
      <tbody>{readings.slice(-40).reverse().map((r) => <tr key={r.at}><td>{demo ? duration(r.at) : clock(r.at)}</td>{METRICS.map((m) => <td key={m.name}>{(m.show ?? ((n: number | null) => fixed(n, m.digits)))(m.pick(r))}</td>)}</tr>)}</tbody></table></div>);
}
