/** Which model the network shows, in which state, and how far its connections have formed. A pure function of the
 *  events and the time. Only a provider's own answer makes a model "loaded"; a request does not. */
import { callTimes, text } from "../lib/run";
import type { ModelEvent, Run } from "../types";

export type { ModelEvent };
export interface Stage {
  provider: string; model: string | null; state: ModelEvent["state"] | "none"; confirmed: boolean; since: number | null; source: string | null;
  percent: number | null; detail: string | null;
  /** The structure shown before this one, and when it began to give way. */
  previous: string | null; previousProvider: string; changedAt: number | null; previousForm: number;
  /** 0: no connections. 1: all of them. */
  form: number;
  target: number; // the form when nothing moves any more
  resident: string[]; // other models last confirmed as loaded
}
export const RELEASE_SECONDS = 1.2, MOVE_SECONDS = 1.9, FORM_SECONDS = 1.7;
/** New connections begin to grow at this share of the movement, and move along with their neurons. */
const FORM_AFTER = 0.45;
/** Until a load is confirmed only this share of the new connections is drawn. */
export const UNCONFIRMED = 0.16;
const FORMS: Record<ModelEvent["state"], number> = { requested: UNCONFIRMED, loading: UNCONFIRMED, loaded: 1, unloading: 0.45, unloaded: 0.05, failed: 0, cancelled: 0, unavailable: 0.3, unknown: UNCONFIRMED };
const NONE_FORM = 1;
const ARRIVING = new Set(["requested", "loading", "loaded"]);
/** Only an answer or a finished load moves the view from one loaded model to another; a list of loaded models does not. */
const LISTING = /check/;

const real = (execution: unknown) => typeof execution === "string" && /real/.test(execution);
const known = new WeakMap<Run, ModelEvent[]>();
/** The demonstration states its model events. For a recorded run they follow from its calls to real models. */
export function modelEventsOf(run: Run): ModelEvent[] {
  if (run.models) return run.models;
  const cached = known.get(run);
  if (cached) return cached;
  const out: ModelEvent[] = [];
  for (const s of run.spans) {
    const model = text(s.detail.model) ?? text(s.detail.served_model);
    if (s.kind !== "call" || !model || !real(s.detail.execution ?? run.mode) || s.status === "waiting" || s.detail.unsent === true) continue;
    const known = s.end ?? s.start, add = (at: number, state: ModelEvent["state"], source: string) => out.push({ at, known: Math.max(known, at), provider: text(s.detail.provider) ?? "", model, state, source, percent: null, detail: null });
    const { queued, ready, load } = callTimes(s), sent = s.detail.managed === true ? ready : queued;
    if (s.end === null) add(sent, "requested", "request sent, no answer yet");
    else if (s.status !== "ok") { add(sent, "requested", "request sent"); add(s.end, "unknown", "the request ended without an answer"); }
    else if (load !== null) { if (load > 0.05) add(Math.max(ready - load, queued), "loading", "recorded load time"); add(ready, "loaded", "recorded load time"); }
    else { add(sent, "requested", "request sent"); add(s.end, "loaded", "answer from the model"); }
  }
  out.sort((a, b) => a.at - b.at);
  known.set(run, out);
  return out;
}

interface Named { provider: string; model: string | null }
/** Two providers can serve models of the same name: they are different models. A source that does not name its provider
 *  is matched by the model's name. */
export const sameModel = (a: Named, b: Named): boolean => a.model === b.model && (!a.provider || !b.provider || a.provider === b.provider);

const ease = (t: number) => { const x = Math.min(Math.max(t, 0), 1); return x * x * (3 - 2 * x); };

export function stageAt(events: readonly ModelEvent[], at: number): Stage {
  let stage: Stage = { provider: "", model: null, state: "none", confirmed: false, since: null, source: null, percent: null, detail: null, previous: null, previousProvider: "", changedAt: null, previousForm: 0, form: NONE_FORM, target: NONE_FORM, resident: [] };
  let from = NONE_FORM, to = NONE_FORM, begins = -Infinity;
  const formAt = (t: number) => from + (to - from) * ease((t - begins) / (to > from ? FORM_SECONDS : RELEASE_SECONDS));
  const loaded = new Map<string, Named>(), key = (e: Named) => JSON.stringify([e.provider, e.model]);
  for (const e of events) {
    if (e.at > at) break;
    if (e.state === "loaded") loaded.set(key(e), e); else if (!["requested", "unknown", "unavailable"].includes(e.state)) loaded.delete(key(e));
    const same = sameModel(e, stage);
    if (same && stage.state === "loaded" && (e.state === "requested" || e.state === "unknown")) continue; // neither says that it is gone
    if (!same && !ARRIVING.has(e.state)) continue;
    if (!same && stage.state === "loaded" && loaded.has(key(stage)) && e.state === "loaded" && LISTING.test(e.source)) continue;
    const target = e.state === "loading" && e.percent !== null ? UNCONFIRMED + (0.5 - UNCONFIRMED) * (e.percent / 100) : FORMS[e.state], held = formAt(e.at);
    if (same) { from = held; begins = Math.max(e.at, target > held ? (stage.changedAt ?? -Infinity) + MOVE_SECONDS * FORM_AFTER : -Infinity); }
    else { stage = { ...stage, previous: stage.model, previousProvider: stage.provider, previousForm: held, changedAt: e.at }; from = 0; begins = e.at + MOVE_SECONDS * FORM_AFTER; }
    to = target;
    stage = { ...stage, provider: e.provider, model: e.model, state: e.state, confirmed: e.state === "loaded", since: e.at, source: e.source, percent: e.percent, detail: e.detail };
  }
  return { ...stage, form: formAt(at), target: to, resident: [...loaded.values()].filter((x) => !sameModel(x, stage)).map((x) => (x.provider ? `${x.model} (${x.provider})` : x.model!)) };
}
/** Whether the picture still changes because of the last event. */
export const settling = (stage: Stage, at: number): boolean => Math.max(stage.since ?? -Infinity, (stage.changedAt ?? -Infinity) + MOVE_SECONDS) + FORM_SECONDS + 0.4 > at;
export const moveAt = (stage: Stage, at: number): number => (stage.changedAt === null ? 1 : ease((at - stage.changedAt - 0.25) / MOVE_SECONDS));
export const releaseAt = (stage: Stage, at: number): number => (stage.changedAt === null ? 0 : stage.previousForm * (1 - ease((at - stage.changedAt) / RELEASE_SECONDS)));
export const STATE_NAMES: Record<Stage["state"], string> = { none: "No model", requested: "Requested, not confirmed", loading: "Loading", loaded: "Loaded", unloading: "Unloading", unloaded: "Not loaded", failed: "Load failed", cancelled: "Load cancelled", unavailable: "Provider not reachable", unknown: "State not reported" };
