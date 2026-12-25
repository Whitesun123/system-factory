import { create } from "zustand";
import { api, ApiError, type StartRun } from "./lib/api";
import { NO_FILTER, type RunFilter } from "./lib/filter";
import { fromHash, toHash, type Page, type Spot } from "./lib/route";
import { range, stateAt, type RunState } from "./lib/run";
import { connect, type Connection } from "./lib/stream";
import * as feed from "./neural/feed";
import { modelSignals, slotSignals } from "./neural/signals";
import type { Action, Conversation, ConversationHead, ModelEvent, ModelFacts, Reading, Run, RunHead, Session } from "./types";

export type Mode = "live" | "demo";
export type LiveView = "network" | "activity" | "hardware" | "timeline";
export type Quality = "auto" | "high" | "low";
export type Density = "light" | "standard" | "dense";
export type { Page, Spot } from "./lib/route";
export type Theme = "system" | "light" | "dark";
/** `null` follows the present; otherwise a recorded moment is replayed. */
export interface Playback { runId: number; at: number; playing: boolean; speed: number }
export interface Settings { quality: Quality; density: Density; motion: "system" | "reduced" | "full"; actor: string; project: string; theme: Theme; diff: "unified" | "split" }

const HISTORY = 600;
export const STALE_SECONDS = 10;
const saved = <T,>(key: string, fallback: T): T => {
  try { return { ...fallback, ...(JSON.parse(localStorage.getItem(key) ?? "{}") as object) } as T; } catch { return fallback; }
};

interface State {
  mode: Mode; page: Page; view: LiveView;
  /** The place inside the shown workflow that a link or a button points at. */
  spot: Spot | null; filter: RunFilter;
  /** Comments being written for a decision, by workflow, with the result each was written for. They survive a lost connection and a changed page. */
  comments: Record<number, { text: string; sha: string | null }>;
  /** In a narrow window the list covers the page, and the live panel is a drawer. */
  list: boolean; drawer: boolean; selected: string | null; session: Session | null; connection: Connection;
  /** Everything shown was read again since the connection came back. Decisions wait for it. */
  synced: boolean;
  lastSeen: number | null; clockOffset: number; readings: Reading[]; runs: RunHead[]; loaded: Record<number, Run>;
  demo: Run | null; conversations: ConversationHead[]; talks: Record<string, Conversation>;
  /** What providers said about their models in this session of the server, and what is known of their architecture. */
  modelLog: ModelEvent[]; facts: ModelFacts;
  drafts: Record<string, { text: string; status: string; model: string | null; limit: number | null; since: number; first: number | null; pieces: number }>; playback: Playback | null; compose: "chat" | "workflow"; visit: number; notice: string | null; settings: Settings;
}
export const useStore = create<State>(() => ({
  mode: new URLSearchParams(location.search).get("mode") === "demo" ? "demo" : "live",
  page: { kind: "conversation", id: null }, spot: null, filter: NO_FILTER, comments: {}, list: false, drawer: false, view: "network", selected: null, session: null, connection: "connecting", synced: false,
  lastSeen: null, clockOffset: 0, readings: [], runs: [], loaded: {}, demo: null, conversations: [], talks: {}, drafts: {},
  modelLog: [], facts: [], playback: null, compose: "workflow", visit: 0, notice: null, settings: saved<Settings>("sf-settings", { quality: "auto", density: "standard", motion: "system", actor: "", project: "", theme: "dark", diff: "unified" }),
}));
const { getState: get, setState: set } = useStore;

/** Report a failure to the person. Nothing is retried or replaced. */
export async function attempt<T>(work: () => Promise<T>): Promise<T | undefined> {
  try {
    return await work();
  } catch (e) {
    set({ notice: e instanceof ApiError || e instanceof Error ? e.message : String(e) });
    return undefined;
  }
}

export const now = () => Date.now() / 1000 + get().clockOffset;

// ---- which run the live panel shows, and at which moment
export function focusedRun(s: State): Run | null {
  if (s.mode === "demo") return s.demo;
  const id = focusedId(s);
  return id === null ? null : s.loaded[id] ?? null;
}
export function focusedId(s: State): number | null {
  if (s.playback) return s.playback.runId; // the panel shows the run that is being replayed
  if (s.page.kind === "run") return s.page.id;
  if (s.page.kind === "conversation" && s.page.id) {
    const linked = s.talks[s.page.id]?.messages.filter((m) => m.workflow_id !== null).at(-1)?.workflow_id;
    if (linked != null) return linked;
  }
  const active = s.runs.filter((r) => r.state === "running" || r.state === "queued");
  return (active.at(-1) ?? s.runs[0])?.id ?? null;
}
export function momentOf(run: Run): number {
  const p = get().playback;
  if (p && p.runId === run.id) return p === fine.of ? fine.at : p.at;
  return run.origin === "demo" ? 0 : Math.floor(now() * 60) / 60; // one moment per frame
}
const memo = new WeakMap<Run, { at: number; state: RunState }>();
export function currentState(run: Run): RunState {
  const at = momentOf(run), known = memo.get(run);
  if (known?.at === at) return known.state;
  const state = stateAt(run, at);
  memo.set(run, { at, state });
  return state;
}
export const isReplay = (s: State, run: Run | null) => !!run && run.origin === "live" && s.playback?.runId === run.id;

// ---- playback
/** The exact playback moment, read per frame by the 3D views. The store follows ten times a second. */
let fine: { of: Playback | null; at: number } = { of: null, at: 0 };
const COMMIT_MS = 100;
export function seek(run: Run, at: number, playing = get().playback?.playing ?? false): void {
  const [start, end] = range(run, now());
  set({ playback: { runId: run.id, at: Math.min(Math.max(at, start), end), playing, speed: get().playback?.speed ?? 1 } });
}
export function togglePlay(run: Run): void {
  const p = get().playback, [start, end] = range(run, now());
  if (!p || p.runId !== run.id || p.at >= end) seek(run, start, true);
  else set({ playback: { ...p, playing: !p.playing } });
}
export const setSpeed = (speed: number) => { const p = get().playback; if (p) set({ playback: { ...p, at: p === fine.of ? fine.at : p.at, speed } }); };
export const goLive = () => set({ playback: null });
let ticking = 0, committed = 0;
export function tick(time: number): void {
  const p = get().playback, run = !p ? null : get().mode === "demo" ? get().demo : get().loaded[p.runId], elapsed = ticking ? Math.min((time - ticking) / 1000, 0.25) : 0;
  ticking = time;
  if (!p?.playing || !run || run.id !== p.runId) return;
  const end = range(run, now())[1], at = Math.min((p === fine.of ? fine.at : p.at) + elapsed * p.speed, end);
  fine = { of: p, at };
  if (time - committed < COMMIT_MS && at < end) return;
  committed = time;
  const next = { ...p, at, playing: at < end };
  fine = { of: next, at };
  set({ playback: next });
}

// ---- server data
/** Answers can arrive out of order: one that was asked for earlier never replaces a later one. */
let asked = 0;
const applied = new Map<string, number>();
async function newest<T>(key: string, read: () => Promise<T>, apply: (value: T) => void): Promise<void> {
  const mine = ++asked, value = await read();
  if (mine < (applied.get(key) ?? 0)) return;
  applied.set(key, mine);
  apply(value);
}
const refreshRuns = () => newest("runs", api.runs, (runs) => set({ runs }));
export async function loadRun(id: number): Promise<void> {
  await newest(`run ${id}`, () => api.run(id), (run) => set((s) => ({ loaded: { ...s.loaded, [id]: run } })));
}
export const refreshFacts = () => newest("facts", api.facts, ({ models }) => set({ facts: models })).catch(() => undefined);
export const refreshSession = () => attempt(async () => { const session = await api.session(); set({ session }); });
const refreshTalks = () => newest("talks", api.conversations, (conversations) => set({ conversations }));
export async function loadTalk(id: string): Promise<void> {
  await newest(`talk ${id}`, () => api.conversation(id), (talk) => set((s) => ({ talks: { ...s.talks, [id]: talk } })));
}
const pending = new Set<number>();
let flush: ReturnType<typeof setTimeout> | undefined;
/** Changes arrive in bursts; read each changed run once per burst. */
function changed(id: number): void {
  pending.add(id);
  flush ??= setTimeout(async () => {
    const ids = [...pending];
    pending.clear();
    flush = undefined;
    const wanted = ids.filter((i) => i in get().loaded || i === focusedId(get()));
    if (!settled(await Promise.allSettled([refreshRuns(), ...wanted.map(loadRun)]))) set({ synced: false }); // read again soon
  }, 150);
}
const settled = (all: PromiseSettledResult<unknown>[]) => all.every((r) => r.status === "fulfilled");
/** Only a complete read that began after the connection came back makes the page current. */
let syncing: object | null = null;
async function sync(clear = false): Promise<void> {
  const mine = syncing = {};
  const complete = await reloadAll(clear);
  if (syncing !== mine) return;
  syncing = null;
  if (get().connection === "live") set({ synced: complete });
}
/** True if every workflow shown was read. */
async function reloadAll(clear: boolean): Promise<boolean> {
  const s = get(), page = s.page, talk = page.kind === "conversation" && page.id ? [page.id] : [];
  const runs = new Set([...Object.keys(s.loaded).map(Number), ...(page.kind === "run" ? [page.id] : [])]);
  if (clear) set({ loaded: {}, runs: [], comments: {}, talks: {}, playback: s.mode === "demo" ? s.playback : null }); // another database: nothing held here is true of it
  const [read] = await Promise.all([Promise.allSettled([refreshRuns(), ...[...runs].map(loadRun)]), Promise.allSettled([refreshTalks(), ...talk.map(loadTalk)])]);
  return settled(read);
}

/** Shows what the address names, without adding to the history. An address we do not know shows the start page. */
function follow(): void {
  const mode = new URLSearchParams(location.search).get("mode") === "demo" ? "demo" : "live";
  if (mode !== get().mode) enter(mode); // the browser's back button leads across the two
  if (mode === "demo") return;
  const { page, spot } = fromHash(location.hash) ?? { page: { kind: "conversation", id: null } as Page, spot: null };
  if (toHash(page, spot) !== toHash(get().page, get().spot)) open(page, spot);
}

export function start(): () => void {
  void attempt(async () => {
    const session = await api.session();
    set({ session });
    if (session.demo && !/^#\/./.test(location.hash) && !new URLSearchParams(location.search).has("mode")) setMode("demo");
  });
  if (get().mode === "demo") setMode("demo");
  else follow();
  addEventListener("popstate", follow);
  void attempt(() => Promise.all([refreshRuns(), refreshTalks()]));
  void api.history().then(({ readings }) => set((s) => ({ readings: s.readings.length ? s.readings : readings })), () => undefined);
  const close = connect("/api/v2/stream", {
    connection: (connection) => { if (connection === "disconnected") feed.interrupted(now()); if (connection !== "live") syncing = null; set({ connection, synced: false }); },
    hello: (h, first) => {
      set({ clockOffset: h.at - Date.now() / 1000, lastSeen: h.at });
      if (h.reset) feed.reset();
      if (!first) feed.interrupted(h.at);
      void sync(h.reset); // whatever changed while we were away, or between opening the page and this answer
    },
    event: (e) => { set({ lastSeen: now() }); changed(e.workflow_id); },
    run: changed,
    telemetry: (r) => { feed.offer("slot", slotSignals(get().readings.at(-1), r), now()); set((s) => ({ lastSeen: r.at, readings: s.readings.at(-1)?.at === r.at ? [...s.readings.slice(0, -1), r] : [...s.readings, r].slice(-HISTORY) })); },
    models: (modelLog) => { feed.offer("models", modelSignals(modelLog), now()); set({ modelLog }); void refreshFacts(); },
    model: (e) => { feed.offer("models", modelSignals([e]), now()); set((s) => ({ modelLog: [...s.modelLog, e].slice(-200) })); void refreshFacts(); },
    progress: feed.progress,
    cells: feed.cells,
  });
  const fallback = setInterval(() => { if (!get().synced && !syncing) void sync(); }, 5000);
  return () => { close(); clearInterval(fallback); removeEventListener("popstate", follow); };
}

// ---- commands
/** `visit` changes when a person opens something, so unsent text never moves to another conversation. */
export const go = (page: Page, spot: Spot | null = null) => {
  address(page, spot, get().mode === "live" && toHash(page, spot) !== location.hash);
  open(page, spot);
};
function address(page: Page, spot: Spot | null, add: boolean): void {
  const url = new URL(location.href);
  url.hash = get().mode === "live" ? toHash(page, spot).slice(1) : "";
  history[add ? "pushState" : "replaceState"](null, "", url);
}
/** Go to a place inside a workflow. The demonstration has no address of its own. */
export const look = (run: Run, spot: Spot | null) => (run.origin === "demo" ? set({ spot }) : go({ kind: "run", id: run.id }, spot));
function open(page: Page, spot: Spot | null): void {
  const before = get().page, same = page.kind === "run" && before.kind === "run" && before.id === page.id;
  set({ page, spot, list: false, ...(same ? {} : { drawer: false }), ...(same ? {} : { selected: null, visit: get().visit + 1 }), ...(get().mode === "live" && !(same && spot) ? { playback: null } : {}) });
  if (page.kind === "run") void attempt(() => loadRun(page.id));
  if (page.kind === "conversation" && page.id) void attempt(() => loadTalk(page.id!));
}
export function setMode(mode: Mode): void {
  const url = new URL(location.href);
  url.searchParams.set("mode", mode);
  url.hash = "";
  history.replaceState(null, "", url);
  enter(mode);
}
function enter(mode: Mode): void {
  set({ mode, selected: null, playback: null, spot: null, list: false, page: { kind: "conversation", id: null } });
  if (mode === "demo") void attempt(async () => {
    const demo = get().demo ?? await api.demo();
    if (get().mode === "demo") set({ demo, playback: { runId: demo.id, at: 0, playing: true, speed: 1 } });
  });
}
export const setSettings = (change: Partial<Settings>) => {
  const settings = { ...get().settings, ...change };
  localStorage.setItem("sf-settings", JSON.stringify(settings));
  set({ settings });
};
export async function act(id: number, action: Action, sha: string | null = null, comment = ""): Promise<boolean> {
  const decision = action === "approve" || action === "reject";
  const done = await attempt(() => api.act(id, action, decision ? { actor: get().settings.actor, comment, artifact_sha256: sha } : undefined));
  await attempt(() => Promise.all([refreshRuns(), loadRun(id)]));
  if (done !== undefined && decision) writeComment(id, "", null);
  return done !== undefined;
}
export const writeComment = (id: number, text: string, sha: string | null) => set((s) => ({ comments: { ...s.comments, [id]: { text, sha } } }));
export async function ensureTalk(title: string): Promise<string | undefined> {
  const page = get().page;
  if (page.kind === "conversation" && page.id) return page.id;
  const talk = await attempt(() => api.createConversation(title.trim().slice(0, 80) || "New conversation"));
  if (!talk) return undefined;
  set((s) => ({ talks: { ...s.talks, [talk.id]: talk }, page: { kind: "conversation", id: talk.id } }));
  address(get().page, null, false);
  void refreshTalks();
  return talk.id;
}
export async function startRun(body: StartRun): Promise<boolean> {
  const conversation = await ensureTalk(body.title ?? get().session?.samples.find((s) => s.key === body.sample)?.title ?? "");
  if (!conversation) return false;
  const made = await attempt(() => api.start({ ...body, conversation }));
  await attempt(() => Promise.all([loadTalk(conversation), refreshRuns(), ...(made ? [loadRun(made.id)] : [])]));
  return made !== undefined;
}
/** The project the person chose last, or the included one when that is no longer offered. */
export const chosenProject = (s: State) => s.session?.projects.find((p) => p.id === s.settings.project) ?? s.session?.projects.find((p) => p.id === s.session?.project);
/** The window added, updated or removed ("") a project. */
export async function projectChanged(id: string): Promise<void> {
  await refreshSession();
  if (!id) return;
  setSettings({ project: id });
  set({ compose: "workflow" });
  if (get().mode === "live" && get().page.kind !== "conversation") go({ kind: "conversation", id: null });
}
export async function sendChat(text: string, role: string, attachments: string[]): Promise<boolean> {
  const id = await ensureTalk(text);
  if (!id) return false;
  const draft = (change: Partial<State["drafts"][string]>) =>
    set((s) => ({ drafts: { ...s.drafts, [id]: { text: "", status: "sending", model: null, limit: null, since: now(), first: null, pieces: 0, ...s.drafts[id], ...change } } }));
  const tell = (id: string, title: string, tone: feed.Tone, strength = 0.8) => feed.tell({ id, title, tone, strength, region: "talk", source: "Chat stream" }, now());
  const drop = () => set((s) => ({ drafts: Object.fromEntries(Object.entries(s.drafts).filter(([k]) => k !== id)) }));
  draft({ text: "", status: "sending" });
  let accepted = false;
  await attempt(() => api.send(id, { text, role, attachments }, (item) => {
    if (item.type === "started") { accepted = true; void loadTalk(id).catch(() => undefined); }
    if (item.type === "status") {
      draft({ status: item.status, ...(item.model ? { model: item.model, limit: item.context_limit ?? null } : {}) });
      if (item.status === "generating") tell("sent", "Request sent", "inference");
      if (item.status === "reasoning") tell("reasoning", "The model is reasoning. Its text is not shown", "inference");
    }
    if (item.type === "discard") draft({ text: "" });
    if (item.type === "text") {
      const d = get().drafts[id];
      feed.piece(now());
      draft({ status: "generating", text: (d?.text ?? "") + item.text, pieces: (d?.pieces ?? 0) + 1, first: d?.first ?? now() });
    }
    if (item.type === "done") {
      const ended = { complete: ["Answer complete", "inference"], stopped: ["Answer stopped", "waiting"], cut_off: ["Answer reached its length limit", "loading"] }[item.status] ?? ["Answer failed", "bad"];
      tell("done", ended[0]!, ended[1] as feed.Tone, 1);
    }
  }));
  await attempt(() => Promise.all([loadTalk(id), refreshTalks()]));
  drop();
  return accepted;
}
export async function removeTalk(id: string): Promise<void> {
  await attempt(() => api.deleteConversation(id));
  const page = get().page;
  if (page.kind === "conversation" && page.id === id) go({ kind: "conversation", id: null });
  await attempt(refreshTalks);
}
export async function renameTalk(id: string, title: string): Promise<void> {
  await attempt(() => api.renameConversation(id, title));
  await attempt(() => Promise.all([refreshTalks(), loadTalk(id)]));
}

/** The reading that belongs to what is shown: synthetic in the demonstration, this machine's otherwise. */
export function readingsFor(s: State): Reading[] {
  if (s.mode !== "demo") return s.readings;
  const at = s.playback?.at ?? 0;
  return s.demo?.telemetry?.filter((r) => r.at <= at) ?? [];
}
export const isStale = (s: State) => s.mode === "live" && (s.connection !== "live" || s.lastSeen === null || now() - s.lastSeen > STALE_SECONDS);
