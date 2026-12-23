/** Live observations that only the network shows: arrivals, streamed pieces and engine figures. Kept outside the store
 *  because they change many times a second and are read once per frame. Nothing here is stored or replayed. */
import type { Cells, ModelEvent, Progress, Run } from "../types";
import type { RegionId } from "./regions";
import { modelEventsOf } from "./lifecycle";
import { Arrivals, LATE_SECONDS, signalsOf, type Shown, type Signal } from "./signals";
import type { Tone } from "./tones";

export type { Tone };
/** `count` tokens or streamed pieces that arrived together. */
export interface Flash { at: number; region: RegionId | null; count: number; from: number }
export const FLASH_SECONDS = 1.1;

let arrivals = new Arrivals(), flashes: Flash[] = [], counted = 0, told = 0;
let latest: Progress | null = null, measured: Cells | null = null;

export const offer = (scope: string, signals: readonly Signal[], now: number): void => arrivals.offer(scope, signals, now);
/** Model events that a running workflow recorded while this page watched. An older record is history: it says nothing
 *  about which model is loaded now. */
let observed: ModelEvent[] = [], used: { run: Run; last: string } | null = null;
export const observedModels = (): ModelEvent[] => observed;
export function offerRun(run: Run, now: number): void {
  arrivals.offer(scopeOf(run), signalsOf(run), now, true);
  if (used?.run === run) return;
  const events = modelEventsOf(run), e = events.reduce<ModelEvent | undefined>((a, b) => (a && (a.known ?? a.at) > (b.known ?? b.at) ? a : b), undefined);
  const last = e ? `${run.id}/${e.known}/${e.at}/${e.state}` : "";
  if (e && last !== used?.last && (e.known ?? e.at) >= since && now - (e.known ?? e.at) <= LATE_SECONDS) observed = [...observed, { ...e, at: now }].slice(-50);
  used = { run, last };
}
let since = -Infinity;
export const scopeOf = (run: Run): string => `run ${run.id}`;
/** Whether a live event belongs to what is shown: the run in view, or the machine and this page. */
export const belongs = (x: Shown, run: Run | null): boolean => !x.scope?.startsWith("run ") || (run !== null && x.scope === scopeOf(run));
/** An event that this page itself has just received. */
export function tell(event: Pick<Signal, "id" | "title" | "tone" | "strength" | "region" | "source">, now: number): void {
  arrivals.offer("page", [], now);
  arrivals.offer("page", [{ ...event, id: `${event.id}:${told++}`, at: now, kind: "burst", from: null, agent: null }], now);
}
export const active = (now: number): Shown[] => arrivals.active(now);

export const recent = (): Shown[] => arrivals.recent;

/** One piece of streamed text. A piece is what the server sent at once; it can hold more or less than one token. */
export const piece = (at: number): void => flash({ at, region: "talk", count: 1, from: counted++ });
function flash(f: Flash): void { flashes = [...flashes.filter((x) => f.at - x.at < FLASH_SECONDS), f]; }
export const flashing = (now: number): Flash[] => (flashes = flashes.filter((f) => now - f.at < FLASH_SECONDS));

export function progress(p: Progress): void {
  const before = latest;
  latest = p;
  if (p.at < (before?.at ?? 0)) return;
  if (!before) return;
  const made = grown(before, p, "generated");
  if (made) flash({ at: p.at, region: null, count: made, from: before.generated ?? 0 }); // the view knows which agent waits for this model
  offer("progress", [], p.at);
  offer("progress", readingSignal(before, p, null), p.at);
}
export const progressNow = (now: number): Progress | null => (latest && now - latest.at < LATE_SECONDS && latest.stage !== "idle" ? latest : null);
export const cells = (c: Cells): void => { measured = c; };
export const cellsNow = (now: number): Cells | null => (measured && now - measured.at < LATE_SECONDS ? measured : null);

/** How much a counter grew between two readings of the same request. A smaller value is a new request: no growth is known. */
export function grown(a: Progress, b: Progress, key: "generated" | "prompt_done"): number {
  const x = a[key], y = b[key];
  return a.model === b.model && a.provider === b.provider && a.agent === b.agent && x !== null && y !== null && y > x ? y - x : 0;
}
export function readingSignal(before: Progress, p: Progress, region: RegionId | null): Signal[] {
  const read = grown(before, p, "prompt_done");
  return read ? [{ id: `read:${p.at}`, at: p.at, kind: "burst", region, from: null, tone: "loading", strength: 0.45, title: `Read ${read.toLocaleString("en-US")} prompt tokens`, agent: null, source: p.source }] : [];
}
/** The tokens reported by recorded readings, each at the time of its reading. */
export function recordedFlashes(readings: readonly Progress[], at: number, regionOf: (p: Progress) => RegionId): Flash[] {
  const out: Flash[] = [];
  readings.forEach((p, i) => { const before = readings[i - 1]; if (before && p.at <= at && at - p.at < FLASH_SECONDS) { const count = grown(before, p, "generated"); if (count) out.push({ at: p.at, region: regionOf(p), count, from: before.generated ?? 0 }); } });
  return out;
}

/** The connection was lost, or is back: `now` is where the present begins. */
export function interrupted(now: number): void { arrivals.restart(now); since = now; flashes = []; latest = null; measured = null; }
export function reset(): void { interrupted(-Infinity); arrivals = new Arrivals(); observed = []; used = null; counted = told = 0; }
