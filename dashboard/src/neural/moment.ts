/** What the network shows at one moment: the only thing the renderer knows. Live, replayed and demonstration data and,
 *  one day, figures from inside an engine all arrive through this shape, so a new source needs no change in it. */
import { stateAt, type RunState } from "../lib/run";
import { currentState, focusedRun, isReplay, isStale, momentOf, now, useStore } from "../store";
import type { Cells, ModelEvent, Progress, Run } from "../types";
import * as feed from "./feed";
import { modelEventsOf, sameModel, settling, stageAt, type Stage } from "./lifecycle";
import { holdsOf, regionOf, type Hold, type RegionId } from "./regions";
import { modelSignals, recorded, signalsOf, type Shown, type Signal } from "./signals";

export interface Moment {
  at: number; signals: Shown[]; holds: Map<RegionId, Hold>; stage: Stage; flashes: feed.Flash[]; progress: Progress | null;
  /** Measured inside the engine. Null everywhere today: no provider supplies it. */
  cells: Cells | null;
  /** False while the connection is lost: the picture is then the last known one and nothing in it is active. */
  current: boolean;
  /** Whether anything on screen still changes. When not, no frame is drawn. */
  moving: boolean;
  /** Recorded time that stands still: only another moment changes the picture. */
  frozen: boolean;
}
type State = ReturnType<typeof useStore.getState>;

const merged = new WeakMap<Run, Signal[]>();
const EMPTY: ModelEvent[] = [];
/** Everything a recorded or synthetic run contains that can light the network. */
export function recordedSignals(run: Run): Signal[] {
  const cached = merged.get(run);
  if (cached) return cached;
  const place = (p: Progress) => regionOf(p.agent ?? "", run.agents);
  const reading = (run.progress ?? []).flatMap((p, i, all) => (i ? feed.readingSignal(all[i - 1]!, p, place(p)) : []));
  const out = [...signalsOf(run), ...modelSignals(modelEventsOf(run)), ...reading].sort((a, b) => a.at - b.at);
  merged.set(run, out);
  return out;
}
let joined: { seen: ModelEvent[]; log: ModelEvent[]; out: ModelEvent[] } | null = null;
/** What the server observed, and what a workflow recorded while this page watched. Never the record of an old run. */
function liveModelEvents(log: ModelEvent[]): ModelEvent[] {
  const seen = feed.observedModels();
  if (joined?.seen === seen && joined.log === log) return joined.out;
  // the end of a call is recorded after the fact: what the server has observed of that model since then is newer
  const out = [...seen.filter((e) => !log.some((o) => sameModel(o, e) && o.at > (e.known ?? e.at))), ...log].sort((a, b) => a.at - b.at);
  joined = { seen, log, out };
  return out;
}

export function momentNow(s: State = useStore.getState()): Moment {
  const run = focusedRun(s), replay = isReplay(s, run);
  if (s.mode === "demo" && !run) return blank(now(), stageAt(EMPTY, 0), true); // still loading: live data has no place here
  return run && (s.mode === "demo" || replay) ? { ...past(run, momentOf(run)), frozen: !s.playback?.playing } : present(s, run);
}
const blank = (at: number, stage: Stage, current: boolean): Moment => ({ at, signals: [], holds: new Map(), stage, flashes: [], progress: null, cells: null, current, moving: false, frozen: false });
/** The answer being written that the view speaks of: that of the open conversation, else any other. */
export const draftShown = (s: State) => (s.mode === "demo" ? undefined : (s.page.kind === "conversation" && s.page.id ? s.drafts[s.page.id] : undefined) ?? Object.values(s.drafts)[0]);
/** The state of a running workflow, read four times a second: nothing in a record lies in the future. */
const states = new WeakMap<Run, { at: number; state: RunState }>();
function liveState(run: Run, now: number): RunState {
  const at = Math.floor(now * 4) / 4, known = states.get(run);
  if (known?.at === at) return known.state;
  const state = stateAt(run, now);
  states.set(run, { at, state });
  return state;
}

/** The latest events up to the moment, newest last. */
export function latestSignals(count: number, s: State = useStore.getState()): Shown[] {
  const run = focusedRun(s);
  if (!run || !(s.mode === "demo" || isReplay(s, run))) return s.mode === "demo" ? [] : feed.recent().filter((x) => feed.belongs(x, run)).slice(-count);
  const at = momentOf(run), past = recordedSignals(run).filter((x) => x.at <= at);
  // of readings that follow each other only the last is listed
  return past.filter((x, i) => !(x.id.startsWith("read:") && past[i + 1]?.id.startsWith("read:"))).slice(-count).map((signal) => ({ signal, shownAt: signal.at }));
}

/** Recorded time. A pure function of the record and the moment. */
export function past(run: Run, at: number): Moment {
  const signals = recorded(recordedSignals(run), at), stage = stageAt(modelEventsOf(run), at);
  const flashes = feed.recordedFlashes(run.progress ?? [], at, (p) => regionOf(p.agent ?? "", run.agents));
  const progress = run.progress?.findLast((p) => p.at <= at) ?? null;
  return { at, signals, holds: holdsOf(momentState(run, at)), stage, flashes, cells: null, current: true, frozen: false, moving: signals.length > 0 || flashes.length > 0 || settling(stage, at),
    progress: progress && at - progress.at < 1 && sameModel(progress, stage) ? progress : null };
}
const momentState = (run: Run, at: number): RunState => (momentOf(run) === at ? currentState(run) : stateAt(run, at));

const callOpen = (run: Run, agent: string, model: string | null) => run.spans.some((s) => s.kind === "call" && s.end === null && s.agent === agent && s.detail.model === model);

function present(s: State, run: Run | null): Moment {
  const at = now(), current = !isStale(s);
  if (run && current) feed.offerRun(run, at);
  const stage = stageAt(liveModelEvents(s.modelLog), at);
  if (!current) return blank(at, stage, false);
  const holds = holdsOf(run ? liveState(run, at) : null), slot = s.readings.at(-1)?.slot, chatting = draftShown(s), own = <T extends { provider: string; model: string }>(x: T | null) => (x && sameModel(x, stage) ? x : null);
  if (chatting && chatting.status !== "sending") holds.set("talk", { activity: chatting.status === "waiting" || chatting.status === "checking" ? "waiting" : "inference", agent: "Chat" });
  if (stage.state === "requested" || stage.state === "loading") for (const [region, h] of holds) { // it has its turn: its own model is what takes the time
    if (h.activity === "waiting" && slot?.state === "generating" && slot.model === stage.model && run?.agents.some((a) => a.name === h.agent && callOpen(run, a.id, stage.model))) holds.set(region, { ...h, activity: "loading" });
  }
  const busy = [...holds].find(([region, h]) => region !== "control" && (h.activity === "inference" || h.activity === "reviewing"))?.[0], working = busy ?? "control";
  // the slot is also held while a model is loaded or unloaded
  if (slot?.state === "generating") holds.set("control", { activity: busy ? "inference" : "working", agent: null });
  const signals = feed.active(at).filter((x) => feed.belongs(x, run)).map((x) => (x.signal.kind === "burst" && x.signal.region === null ? { ...x, signal: { ...x.signal, region: working } } : x));
  const flashes = feed.flashing(at).map((f) => (f.region === null ? { ...f, region: working } : f));
  return { at, signals, holds, stage, flashes, progress: own(feed.progressNow(at)), cells: own(feed.cellsNow(at)), current, frozen: false, moving: signals.length > 0 || flashes.length > 0 || settling(stage, at) };
}
