/** Every impulse in the network starts here, and each comes from one recorded or observed event. Nothing in this file
 *  or in the renderer creates activity by itself: no timer, no random firing, and no reading of GPU use. */
import { ACTIVITY_NAMES, type Tone } from "./tones";
import { duration, words } from "../lib/format";
import { isFailed, number, spanFailed, spanLabel, text } from "../lib/run";
import type { Reading, Run, Span } from "../types";
import type { ModelEvent } from "./lifecycle";
import { regionOf, type RegionId } from "./regions";

/** burst: spreads from the centre of a region. travel: follows the pathway between two. sweep: through the network. */
export interface Signal {
  id: string; at: number; kind: "burst" | "travel" | "sweep"; region: RegionId | null; from: RegionId | null;
  tone: Tone; strength: number; title: string; agent: string | null; source: string;
}
export const LIFE_SECONDS = 3.2;
/** A live event that arrives later than this is history: it is listed, but it does not fire. */
export const LATE_SECONDS = 10;
const RECENT = 12, SCOPES = 12, REMEMBERED = 600, UNWATCHED_SECONDS = 2;

const spanTone = (s: Span, reviewer: boolean): Tone => (s.kind === "test" ? "testing" : s.kind === "review" || (s.kind === "call" && reviewer) ? "reviewing" : s.kind === "call" ? "inference" : s.kind === "wait" ? "person" : "working");
const known = new WeakMap<Run, Signal[]>();

/** The signals of a run in the order of their time. The same record always gives the same signals. */
export function signalsOf(run: Run): Signal[] {
  const cached = known.get(run);
  if (cached) return cached;
  const agents = new Map(run.agents.map((a) => [a.id, a])), out: Signal[] = [];
  const place = (id: string) => regionOf(id, run.agents), name = (id: string) => agents.get(id)?.name ?? id;
  for (const s of run.spans) {
    const region = place(s.agent), tone = spanTone(s, agents.get(s.agent)?.kind === "reviewer"), who = name(s.agent), source = `Workflow record, ${s.kind} ${s.id}`;
    const base = { kind: "burst" as const, region, from: null, agent: who, source };
    // a tool call and a review are recorded once, when they are done
    if (s.kind !== "tool" && s.kind !== "review") out.push({ ...base, id: `${s.id}${s.end === null ? `:${s.status}` : ""}:start`, at: s.start, tone, strength: s.kind === "step" ? 0.55 : 0.8, title: started(s) });
    if (s.end !== null) out.push({ ...base, id: `${s.id}:end`, at: s.end, region: s.kind === "tool" ? "work" : region, tone: spanFailed(s) ? "bad" : tone, strength: s.kind === "step" ? 0.4 : 1, title: ended(s) });
  }
  for (const m of run.messages) out.push({ id: `message:${m.id}`, at: m.at, kind: "travel", region: place(m.to), from: place(m.from), tone: isFailed(m.label) ? "bad" : m.kind === "review" || m.kind === "verdict" ? "reviewing" : m.kind === "feedback" ? "loading" : "inference", strength: 1, title: `${name(m.from)} to ${name(m.to)}: ${words(m.label)}`, agent: name(m.to), source: `Workflow record, ${m.kind}` });
  for (const e of run.events) if (e.level === "error") out.push({ id: `event:${e.id}`, at: e.at, kind: "burst", region: "control", from: null, tone: "bad", strength: 1, title: e.message, agent: words(e.actor), source: `Workflow event ${e.id}` });
  if (run.finished_at !== null && (run.state === "cancelled" || isFailed(run.state))) out.push({ id: `state:${run.id}:${run.state}`, at: run.finished_at, kind: "sweep", region: null, from: null, tone: run.state === "cancelled" ? "waiting" : "bad", strength: 0.7, title: run.state === "cancelled" ? "Workflow cancelled" : `Workflow ended: ${words(run.state)}`, agent: null, source: "Workflow record, state" });
  out.sort((a, b) => a.at - b.at);
  known.set(run, out);
  return out;
}
const started = (s: Span): string => s.kind === "call" ? (s.status === "waiting" ? "Request prepared, waiting for the GPU slot" : `Request sent: ${words(s.label)}`) : s.kind === "wait" ? "Waiting for a person" : `Started: ${spanLabel(s)}`;
function ended(s: Span): string {
  const took = s.end === null ? "" : ` after ${duration(s.end - s.start)}`, tokens = number(s.detail.output_tokens);
  if (s.kind === "call") return spanFailed(s) ? `Request ended without a usable answer (${words(s.status)})${took}` : `Answer received${took}${tokens === null ? "" : `, ${tokens} tokens`}`;
  if (s.kind === "test") return `${spanLabel(s)}: ${text(s.detail.summary) ?? words(s.status)}`;
  if (s.kind === "tool") return `Tool call: ${words(s.label)}${text(s.detail.path) ? ` ${text(s.detail.path)}` : ""}`;
  return `${s.kind === "review" ? "Review" : words(s.label)}: ${words(s.status)}`;
}

const LIFE: Record<ModelEvent["state"], [Tone, string]> = {
  requested: ["loading", "requested; not confirmed as loaded"], loading: ["loading", "is loading"], loaded: ["inference", "is loaded"], unloading: ["waiting", "is being unloaded"],
  unloaded: ["waiting", "is not loaded"], failed: ["bad", "failed to load"], cancelled: ["waiting", "load cancelled"], unavailable: ["bad", "cannot be reached"], unknown: ["waiting", "state is not reported"] };
export const modelSignals = (events: readonly ModelEvent[]): Signal[] => events.filter((e) => e.state !== "unknown").map((e) => ({
  id: `model:${e.at}:${e.provider}:${e.model}:${e.state}`, at: e.at, kind: e.state === "loaded" || e.state === "failed" ? "sweep" as const : "burst" as const, region: "control" as const, from: null,
  tone: LIFE[e.state][0], strength: 0.9, title: `${e.model} ${LIFE[e.state][1]}`, agent: null, source: `Model state, ${e.source}` }));

/** What changed between two consecutive readings of the slot. A first reading, or one after a gap, is no change. */
export function slotSignals(before: Reading | undefined, after: Reading): Signal[] {
  if (!before?.slot || !after.slot || after.at - before.at > LATE_SECONDS) return [];
  const base = { at: after.at, kind: "burst" as const, region: "control" as const, from: null, agent: null, source: "GPU slot note" }, a = before.slot, b = after.slot, out: Signal[] = [];
  if (a.state !== b.state || a.model !== b.model || a.since !== b.since) out.push({ ...base, id: `slot:${after.at}`, tone: b.state === "generating" ? "inference" : b.state === "free" ? "working" : "bad", strength: 0.8,
    title: b.state === "generating" ? `GPU slot taken by ${b.model ?? "a request"}` : b.state === "free" ? "GPU slot released" : `GPU slot ${words(b.state).toLowerCase()}` });
  if ((after.waiting ?? 0) > (before.waiting ?? 0)) out.push({ ...base, id: `queue:${after.at}`, tone: "waiting", strength: 0.5, title: `${ACTIVITY_NAMES.waiting}: ${after.waiting} request${after.waiting === 1 ? "" : "s"}`, source: "Reserved requests" });
  return out;
}

export interface Shown { signal: Signal; shownAt: number; scope?: string }
/** Recorded time: what is visible at a moment is a function of that moment, so scrubbing and pausing are exact. */
export const recorded = (signals: readonly Signal[], at: number): Shown[] => signals.filter((s) => s.at <= at && at - s.at < LIFE_SECONDS).map((signal) => ({ signal, shownAt: signal.at }));

/** Live arrivals. Each event fires once, when it is first seen, and only if it has just happened. What was already
 *  there when the view opened, or happened during a lost connection, is history. */
export class Arrivals {
  private scopes = new Map<string, { seen: Set<string>; offered: number }>();
  private from = -Infinity;
  private queue: Shown[] = [];
  /** The latest events that fired, for the list beside the picture. */
  recent: Shown[] = [];
  /** `scope` names a source, such as one run. Its first batch is the starting point and only very recent parts fire.
   *  A `watched` source is offered at every look; after a pause in that, its next batch is a starting point again. */
  offer(scope: string, signals: readonly Signal[], now: number, watched = false): void {
    const known = this.scopes.get(scope), first = !known || (watched && now - known.offered > UNWATCHED_SECONDS);
    const late = first ? LIFE_SECONDS : LATE_SECONDS, from = Math.max(this.from, first && known ? known.offered : -Infinity);
    const seen = known?.seen ?? new Set<string>(), fresh = signals.filter((s) => !seen.has(s.id));
    this.scopes.delete(scope); // the one used last stands last
    this.scopes.set(scope, { seen, offered: now });
    if (this.scopes.size > SCOPES) this.scopes.delete(this.scopes.keys().next().value!);
    const ends = new Set(fresh.filter((s) => s.id.endsWith(":end")).map((s) => s.id.slice(0, -4)));
    for (const s of fresh) {
      seen.add(s.id);
      // a start that is only learned together with its end is told by the end
      if (now - s.at <= late && s.at >= from && !(s.id.endsWith(":start") && ends.has(s.id.slice(0, -6)))) { const shown = { signal: s, shownAt: now, scope }; this.queue.push(shown); this.recent = [...this.recent, shown].slice(-RECENT); }
    }
    if (!watched) for (const id of seen) { if (seen.size <= REMEMBERED) break; seen.delete(id); } // a run's own record bounds its set
  }
  active(now: number): Shown[] {
    this.queue = this.queue.filter((s) => now - s.shownAt < LIFE_SECONDS);
    return this.queue;
  }
  /** After a lost connection: whatever happened before `now` is history, also when it is only learned later. */
  restart(now: number): void { this.from = now; this.queue = []; this.recent = []; }
}
