import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { aRun, span } from "../lib/fixtures";
import { useStore } from "../store";
import type { ModelEvent, Progress, Reading } from "../types";
import * as feed from "./feed";
import { inspect } from "./inspect";
import { modelEventsOf, stageAt, UNCONFIRMED } from "./lifecycle";
import { drawn } from "./motion";
import { latestSignals, momentNow, past } from "./moment";
import { PATHWAYS, REGIONS } from "./regions";
import { bitsOf, factRows, factsOf, shapeOf, type Facts } from "./shape";
import { Arrivals, LIFE_SECONDS, modelSignals, signalsOf, slotSignals, type Signal } from "./signals";
import { buildNetwork, SCALE } from "./topology";

const fact = (value: string | number) => ({ value, source: "test" });
const event = (at: number, model: string, state: ModelEvent["state"], source = "test load", percent: number | null = null): ModelEvent => ({ at, model, state, source, percent, provider: "p", detail: null });
const signal = (id: string, at: number): Signal => ({ id, at, kind: "burst", region: "code", from: null, tone: "inference", strength: 1, title: id, agent: null, source: "test" });
const reading = (at: number, more: Partial<Reading> = {}): Reading => ({ at, source: "none", gpus: [], cpu_percent: null, ram_total_mib: null, ram_available_mib: null, ...more });

describe("the network", () => {
  const facts: Facts = { layers: fact(24), heads: fact(16), kv_heads: fact(4), experts: fact(32), experts_used: fact(8), architecture: fact("a"), identity: fact("same") };
  it("is the same for the same model and different for another", () => {
    const a = buildNetwork(shapeOf("m", facts), 2000);
    expect(buildNetwork(shapeOf("m", facts), 2000)).toEqual(a);
    expect(buildNetwork(shapeOf("m", { ...facts, identity: fact("other") }), 2000).position).not.toEqual(a.position);
    expect(shapeOf("m").key).not.toBe(shapeOf("n").key);
  });
  it("joins every neuron it shows into one piece, across both hemispheres", () => {
    for (const shape of [shapeOf(null), shapeOf("m", facts), shapeOf("n", { layers: fact(80) })]) {
      const n = buildNetwork(shape, 3000), index = new Map<string, number>(), parent = Array.from({ length: n.count }, (_, i) => i);
      const root = (i: number): number => { while (parent[i] !== i) i = parent[i] = parent[parent[i]!]!; return i; };
      const key = (a: Float32Array, i: number) => `${a[i * 3]},${a[i * 3 + 1]},${a[i * 3 + 2]}`;
      for (let i = 0; i < n.count; i++) index.set(key(n.position, i), i);
      const join = (a: string, b: string) => { const x = index.get(a), y = index.get(b); if (x !== undefined && y !== undefined) parent[root(x)] = root(y); };
      for (let i = 0; i < n.links.group.length; i += 2) join(key(n.links.position, i), key(n.links.position, i + 1));
      const steps = 18 * 2; // one fibre
      for (const l of [n.tracts, n.bridges]) for (let i = 0; i < l.group.length; i += steps) join(key(l.position, i), key(l.position, i + steps - 1));
      const sizes = new Map<number, number>(); let shown = 0;
      for (let i = 0; i < n.count; i++) if (n.traits[i * 4 + 2]! > 0) { shown++; sizes.set(root(i), (sizes.get(root(i)) ?? 0) + 1); }
      expect(Math.max(...sizes.values()) / shown).toBeGreaterThan(0.97);
    }
  });
  it("has neurons in every region, a pathway for every hand-over, and only finite numbers", () => {
    const n = buildNetwork(shapeOf("m", facts), 3000), found = new Set(Array.from({ length: n.count }, (_, i) => n.traits[i * 4]));
    expect(found.size).toBe(REGIONS.length);
    const pairs = new Set(Array.from({ length: n.tracts.group.length }, (_, i) => `${n.tracts.path[i * 4]}-${n.tracts.path[i * 4 + 1]}`));
    for (const [a, b] of PATHWAYS) expect(pairs).toContain(`${REGIONS.findIndex((r) => r.id === a)}-${REGIONS.findIndex((r) => r.id === b)}`);
    for (const a of [n.position, n.normal, n.traits, n.links.position, n.tracts.position]) expect(a.every(Number.isFinite)).toBe(true);
  });
  it("starts an interrupting change from the neurons as they are drawn", () => {
    const a = buildNetwork(shapeOf("m"), 1500), b = buildNetwork(shapeOf("n"), 1500), size = new Float32Array(1500).fill(1);
    const at = (move: number) => { const out = { position: new Float32Array(4500), normal: new Float32Array(4500), size: new Float32Array(1500) }; drawn({ from: a.position, position: b.position, fromNormal: a.normal, normal: b.normal, fromSize: size, traits: b.traits }, move, out); return out; };
    const far = (x: Float32Array, y: Float32Array) => x.reduce((most, v, i) => Math.max(most, Math.abs(v - y[i]!)), 0);
    expect(far(at(0).position, a.position)).toBeLessThan(1e-4);
    expect(far(at(1).position, b.position)).toBeLessThan(1e-4);
    for (let t = 0.02; t < 1; t += 0.02) expect(far(at(t).position, at(t - 0.02).position)).toBeLessThan(0.5);
  });
  it("runs every impulse along connections that exist, outward from its region", () => {
    const n = buildNetwork(shapeOf("m", facts), 4000), pair = (l: typeof n.links, i: number) => [l.ends[i]!, l.ends[i + 1]!].sort((a, b) => a - b).join(), links = new Set<string>();
    for (let i = 0; i < n.links.ends.length; i += 2) links.add(pair(n.links, i));
    const reached = REGIONS.map(() => new Set<number>()), starts = REGIONS.map(() => new Set<number>()), out = REGIONS.map(() => new Map<number, number>());
    for (let i = 0; i < n.branches.ends.length; i += 2) {
      const region = n.branches.path[i * 4]!, a = n.branches.ends[i]!, b = n.branches.ends[i + 1]!;
      expect(links).toContain(pair(n.branches, i));
      expect(n.branches.path[i * 4 + 6]!).toBeGreaterThanOrEqual(n.branches.path[i * 4 + 2]!); // farther from the hub
      starts[region]!.add(a); reached[region]!.add(b); out[region]!.set(a, (out[region]!.get(a) ?? 0) + 1);
    }
    REGIONS.forEach((r, i) => { // one root for each hub, and it does branch
      expect([...starts[i]!].filter((x) => !reached[i]!.has(x)).length, r.id).toBeLessThanOrEqual(r.hubs.length);
      expect([...out[i]!.values()].filter((x) => x > 1).length, r.id).toBeGreaterThan(4);
    });
  });
  it("never lets an impulse of one independent reviewer into the region of the other", () => {
    const n = buildNetwork(shapeOf("m", facts), 4000), a = REGIONS.findIndex((r) => r.id === "review-a"), b = REGIONS.findIndex((r) => r.id === "review-b");
    for (let i = 0; i < n.branches.ends.length; i++) { const from = n.branches.path[i * 4]!, at = n.traits[n.branches.ends[i]! * 4]!; expect((from === a && at === b) || (from === b && at === a)).toBe(false); }
    for (let i = 0; i < n.bridges.group.length; i++) expect([a, b]).not.toContain(n.bridges.path[i * 4]!);
  });
  it("joins the hemispheres with bridges that cross the middle", () => {
    const n = buildNetwork(shapeOf("m", facts), 3000), steps = 18 * 2;
    for (let i = 0; i < n.bridges.group.length; i += steps) expect(Math.sign(n.bridges.position[i * 3]! / SCALE)).toBe(-Math.sign(n.bridges.position[(i + steps - 1) * 3]!));
  });
  it("tells two models of the same name at different providers apart", () => {
    expect(shapeOf("m", {}, "one").key).not.toBe(shapeOf("m", {}, "two").key);
    expect(shapeOf("m", facts, "one").key).toBe(shapeOf("m", facts, "two").key); // the same content is the same model
    const all = [{ provider: "one", model: "m", facts: { layers: fact(1) } }, { provider: "two", model: "m", facts: { layers: fact(2) } }];
    expect([factsOf(all, "two", "m").layers?.value, factsOf(all, "three", "m"), factsOf(all, "", "m")]).toEqual([2, {}, {}]);
  });
  it("adds one bundle for each reported attention head", () => {
    const segments = (heads: number) => buildNetwork(shapeOf("m", { heads: fact(heads) }), 1500).tracts.group.length;
    expect(segments(24) - segments(12)).toBe(12 * (segments(13) - segments(12)));
  });
  it("says that a fact is missing instead of estimating it", () => {
    expect(factRows({ layers: fact(24) }).filter((r) => r.value !== null).map((r) => r.key)).toEqual(["layers"]);
    expect([bitsOf("NVFP4"), bitsOf("F8_E4M3"), bitsOf("Q4_K_M"), bitsOf("3.00bpw"), bitsOf("STQ_PAIR1"), bitsOf(null)]).toEqual([4, 8, 4, 3, null, null]);
  });
});

describe("model changes", () => {
  it("shows a model as loaded only after the provider confirmed it", () => {
    const events = [event(0, "a", "loaded"), event(10, "b", "requested"), event(40, "b", "loaded")];
    for (const t of [10.1, 12, 25, 39.9]) { const s = stageAt(events, t); expect([s.model, s.confirmed]).toEqual(["b", false]); expect(s.form).toBeLessThanOrEqual(UNCONFIRMED); }
    expect(stageAt(events, 40)).toMatchObject({ state: "loaded", confirmed: true, previous: "a" });
    expect(stageAt(events, 45).form).toBe(1);
  });
  it.each(["failed", "cancelled", "unloaded", "unavailable"] as const)("never forms the network of a load that ended as %s", (state) => {
    const events = [event(0, "a", "loaded"), event(10, "b", "loading"), event(13, "b", state)];
    for (let t = 10; t < 40; t += 0.25) expect(stageAt(events, t).form).toBeLessThan(0.5);
    expect(stageAt(events, 30)).toMatchObject({ model: "b", state, confirmed: false });
  });
  it("changes its connections without a jump, also when events interrupt each other", () => {
    const events = [event(1, "a", "loading"), event(1.4, "a", "loaded"), event(1.9, "a", "unloading"), event(2, "a", "unloaded"), event(2.3, "a", "loading"), event(2.6, "a", "loaded")];
    for (let t = 1.02; t < 8; t += 0.01) expect(Math.abs(stageAt(events, t).form - stageAt(events, t - 0.01).form)).toBeLessThan(0.03);
  });
  it("keeps the model in use when a check only lists another loaded one", () => {
    expect(stageAt([event(0, "a", "loaded"), event(5, "b", "loaded", "provider check")], 9)).toMatchObject({ model: "a", resident: ["b (p)"] });
    expect(stageAt([event(0, "a", "loaded"), event(5, "b", "loaded", "answer from the model")], 9).model).toBe("b");
  });
  it("does not take a model of another provider for the one that is shown", () => {
    const other = { ...event(5, "m", "failed"), provider: "two" }, events = [{ ...event(0, "m", "loaded"), provider: "one" }, { ...other, state: "requested" as const }, { ...other, at: 6 }];
    expect(stageAt(events, 5.5)).toMatchObject({ provider: "two", model: "m", confirmed: false, resident: ["m (one)"] });
    expect(stageAt(events, 9)).toMatchObject({ provider: "two", state: "failed", resident: ["m (one)"] });
  });
  it("uses a load percentage only when one was reported", () => {
    expect(stageAt([event(0, "a", "loading")], 30).percent).toBeNull();
    expect(stageAt([event(0, "a", "loading", "x", 60)], 30).percent).toBe(60);
  });
  it("takes nothing about models from simulated calls, and no load from an open request", () => {
    const call = (execution: string | undefined, end: number | null, status = "ok") => aRun({ mode: execution === "simulated" ? "simulated" : "real", spans: [span("c", "coder", "call", 110, end, end === null ? "inference" : status, { detail: { model: "m", ...(execution ? { execution } : {}) } })] });
    expect(modelEventsOf(call("simulated", 120))).toEqual([]);
    expect(modelEventsOf(call(undefined, null)).map((e) => e.state)).toEqual(["requested"]);
    expect(modelEventsOf(call("real-local", 120)).map((e) => e.state)).toEqual(["requested", "loaded"]);
    expect(modelEventsOf(call("real-local", 120, "timeout")).map((e) => e.state)).toEqual(["requested", "unknown"]);
  });
  it("replays a managed model as loaded only from the time its request was sent", () => {
    const call = (detail: object, status = "ok") => aRun({ mode: "real", spans: [span("c", "coder", "call", 110, 140, status, { detail: { model: "m", execution: "real-local", managed: true, queue_seconds: 2, load_seconds: 5, ...detail } })] });
    expect(modelEventsOf(call({ sent_seconds: 15 })).map((e) => [e.state, e.at])).toEqual([["loading", 120], ["loaded", 125]]); // 8 s went into unloading another model
    expect(modelEventsOf(call({})).map((e) => [e.state, e.at])).toEqual([["loading", 135], ["loaded", 140]]); // unknown: not before the answer
    expect(modelEventsOf(call({ unsent: true, load_seconds: null }, "unavailable"))).toEqual([]); // nothing was sent
  });
});

describe("live events", () => {
  it("fires each event once, in the uneven rhythm in which events arrive, and nothing between them", () => {
    const a = new Arrivals();
    a.offer("run", [], 0);
    const times = [1, 1.02, 1.9, 7.4, 7.41, 22], lit: number[] = [];
    for (let t = 0; t < 30; t += 0.05) { a.offer("run", times.filter((x) => x <= t).map((x) => signal(`e${x}`, x)), t); for (const s of a.active(t)) if (!lit.includes(s.signal.at)) lit.push(s.signal.at); if (t > 12 && t < 21.9) expect(a.active(t)).toHaveLength(0); }
    expect(lit).toEqual(times);
    expect(a.recent).toHaveLength(times.length);
  });
  it("treats what was there before, or arrives much too late, as history", () => {
    const a = new Arrivals();
    a.offer("run", [signal("old", 0), signal("new", 99)], 100);
    expect(a.active(100).map((s) => s.signal.id)).toEqual(["new"]);
    a.offer("run", [signal("delayed", 103), signal("lost", 60)], 108);
    expect(a.active(108).map((s) => [s.signal.id, s.shownAt])).toEqual([["delayed", 108]]);
  });
  it("does not replay after a reconnection what it showed before, or what happened meanwhile", () => {
    const a = new Arrivals();
    a.offer("run", [], 0); a.offer("run", [signal("a", 1)], 1);
    a.restart(1.1);
    expect(a.active(1.1)).toEqual([]);
    a.offer("run", [signal("a", 1), signal("b", 5)], 30);
    expect(a.active(30)).toEqual([]);
    a.offer("run", [signal("c", 31)], 31);
    expect(a.active(31).map((s) => s.signal.id)).toEqual(["c"]);
  });
  it("takes the time of the outage from the clock, also when the old record is offered again first", () => {
    const a = new Arrivals();
    a.offer("run 1", [], 0, true); a.offer("run 1", [], 1, true);
    a.restart(5); // the connection is back
    a.offer("run 1", [], 5, true);
    a.offer("run 1", [signal("outage", 3)], 5.5, true);
    expect(a.active(5.5)).toEqual([]);
    a.offer("run 1", [signal("outage", 3), signal("after", 5.6)], 6, true);
    expect(a.active(6).map((s) => s.signal.id)).toEqual(["after"]);
  });
  it("does not replay what happened while another run was looked at", () => {
    const a = new Arrivals();
    a.offer("run 1", [signal("a", 0)], 0, true); a.offer("run 1", [signal("a", 0)], 1, true);
    a.offer("run 1", [signal("a", 0), signal("away", 2)], 9, true);
    expect(a.active(9)).toEqual([]);
  });
  it("tells a start and its end once when both arrive together", () => {
    const a = new Arrivals();
    a.offer("run", [], 0); a.offer("run", [signal("s:start", 1), signal("s:end", 2)], 2);
    expect(a.active(2).map((s) => s.signal.id)).toEqual(["s:end"]);
  });
  it("reports a slot change only between two close readings, and never GPU use", () => {
    const free = { state: "free", model: null, since: null }, busy = { state: "generating", model: "m", since: 5 }, gpu = (n: number) => [{ index: 0, name: "g", utilization_percent: n, vram_total_mib: 1, vram_used_mib: n, vram_free_mib: 1, temperature_c: n, power_watts: n, power_limit_watts: 1 }];
    expect(slotSignals(reading(1, { slot: free, gpus: gpu(1) }), reading(2, { slot: free, gpus: gpu(99) }))).toEqual([]);
    expect(slotSignals(undefined, reading(2, { slot: busy }))).toEqual([]);
    expect(slotSignals(reading(1, { slot: free }), reading(60, { slot: busy }))).toEqual([]);
    expect(slotSignals(reading(1, { slot: free }), reading(2, { slot: busy }))[0]!.title).toContain("m");
  });
});

describe("the moment shown", () => {
  const initial = useStore.getState(), at = () => Date.now() / 1000;
  beforeEach(() => { feed.reset(); useStore.setState({ ...initial, mode: "live", connection: "live", lastSeen: at(), clockOffset: 0 }); });
  afterEach(() => useStore.setState(initial));
  const gpu = (n: number) => reading(at(), { gpus: [{ index: 0, name: "g", utilization_percent: n, vram_total_mib: 1, vram_used_mib: 1, vram_free_mib: 0, temperature_c: 1, power_watts: 300, power_limit_watts: 360 }] });
  const call = (start: number, end: number | null) => aRun({ id: 7, state: end === null ? "running" : "completed", finished_at: end, spans: [span("c", "coder", "call", start, end, end === null ? "inference" : "ok", { detail: { model: "m", execution: "real-local" } })] });
  const look = (run: ReturnType<typeof aRun>) => useStore.setState({ page: { kind: "run", id: 7 }, loaded: { 7: run } });
  it("does not take the record of an old run for the model that is loaded now", () => {
    look(call(at() - 90000, at() - 89990));
    expect(momentNow().stage).toMatchObject({ model: null, state: "none", confirmed: false });
  });
  it("shows a workflow's model when its answer arrives while the page watches", () => {
    look(call(at() - 1, null));
    expect(momentNow().stage).toMatchObject({ model: "m", state: "requested", confirmed: false });
    look(call(at() - 1, at()));
    expect(momentNow().stage).toMatchObject({ model: "m", state: "loaded" });
    useStore.setState({ page: { kind: "run", id: 8 }, loaded: {} });
    expect(momentNow().stage.model).toBe("m"); // looking elsewhere changes nothing about the model
  });
  it("does not call a model loaded because of an answer when the server has since begun to unload it", () => {
    const t = at(), log = [event(t - 9, "m", "loaded")];
    look(call(t - 5, null)); momentNow();
    look(call(t - 5, t - 0.3)); useStore.setState({ modelLog: [...log, event(t - 0.1, "m", "unloading")] });
    expect(momentNow().stage).toMatchObject({ model: "m", state: "unloading" });
  });
  it("tells a role whose model is being loaded from one that waits for the GPU", () => {
    const t = at(), run = aRun({ id: 7, state: "running", spans: [span("c", "coder", "call", t - 3, null, "waiting", { detail: { model: "m" } })] });
    const slot = (model: string) => [reading(t, { slot: { state: "generating", model, since: t - 3 } })];
    look(run); useStore.setState({ modelLog: [event(t - 2, "m", "loading")], readings: slot("m") });
    expect(momentNow().holds.get("code")?.activity).toBe("loading");
    useStore.setState({ modelLog: [event(t - 2, "other", "loading")], readings: slot("other") });
    expect(momentNow().holds.get("code")?.activity).toBe("waiting");
  });
  it("lists only what belongs to the run in view", () => {
    look(call(at() - 1, null)); momentNow();
    expect(latestSignals(5).map((x) => x.signal.id)).toEqual(["c:inference:start"]);
    useStore.setState({ page: { kind: "run", id: 8 }, loaded: { 8: aRun({ id: 8 }) } });
    expect(latestSignals(5)).toEqual([]);
    expect(momentNow().signals).toEqual([]);
  });
  it("shows no live data in the demonstration while that is loading", () => {
    feed.piece(at()); useStore.setState({ mode: "demo", demo: null, modelLog: [event(at() - 5, "m", "loaded")], drafts: { t: { text: "", status: "generating", model: "m", limit: null, since: at(), first: null, pieces: 1 } } });
    const m = momentNow();
    expect([m.stage.model, m.flashes.length, m.holds.size, latestSignals(5).length]).toEqual([null, 0, 0, 0]);
  });
  it("does not call the last known work current after the connection is lost", () => {
    useStore.setState({ connection: "disconnected" });
    const seen = inspect("talk", momentNow(), { run: null, state: null, slot: undefined, draft: { status: "generating", model: "m", limit: null, since: at(), first: null, pieces: 3 }, answer: undefined, recent: [] });
    for (const name of ["Active agent", "Operation", "Request running for"]) expect(seen.rows.find(([k]) => k === name || (name.startsWith("Request") && k === "Running for"))?.[1] ?? "").toBe("Not known, connection lost");
  });
  it("stays dark and still while idle, whatever the GPU does", () => {
    useStore.setState({ readings: [gpu(2), gpu(100)] });
    const m = momentNow();
    expect([m.signals.length, m.flashes.length, m.holds.size, m.moving, m.cells, m.stage.state]).toEqual([0, 0, 0, false, null, "none"]);
  });
  it("lights one flash for each streamed piece and none after the stream ends", () => {
    for (let i = 0; i < 5; i++) feed.piece(at());
    expect(momentNow().flashes).toHaveLength(5);
    expect(feed.flashing(at() + 2)).toEqual([]);
  });
  it("shows nothing as current while the connection is lost", () => {
    feed.piece(at()); useStore.setState({ connection: "disconnected", modelLog: [event(at() - 50, "m", "loaded")] });
    expect(momentNow()).toMatchObject({ signals: [], flashes: [], current: false, moving: false });
  });
  it("counts reported tokens, not time, and starts again with a new request", () => {
    const p = (t: number, generated: number, done = 10): Progress => ({ at: t, provider: "p", model: "m", stage: "generating", source: "s", prompt_tokens: 10, prompt_done: done, generated, tokens_per_second: 1, context_used: 1, context_limit: 2 });
    const t = at();
    feed.progress(p(t, 5)); expect(momentNow().flashes).toEqual([]);
    feed.progress(p(t, 5)); expect(momentNow().flashes).toEqual([]);
    feed.progress(p(t, 12)); expect(momentNow().flashes[0]!.count).toBe(7);
    feed.progress(p(t, 1)); expect(momentNow().flashes).toHaveLength(1);
  });
  it("passes engine figures on when a source supplies them, and drops old ones", () => {
    const cells = { at: at(), provider: "p", model: "m", kind: "experts" as const, source: "fixture", activity: [0, 3, 1], placement: [], total: 3 };
    useStore.setState({ modelLog: [event(at() - 60, "m", "loaded")] });
    feed.cells(cells); expect(momentNow().cells).toBe(cells);
    feed.cells({ ...cells, model: "other" }); expect(momentNow().cells).toBeNull();
    feed.cells({ ...cells, at: at() - 60 }); expect(momentNow().cells).toBeNull();
  });
  it("gives the same picture for the same recorded moment, with no light in a quiet stretch", () => {
    const run = aRun({ origin: "demo", spans: [span("s", "coder", "step", 10, 40)], models: [event(5, "m", "loaded")] });
    expect(past(run, 10.5)).toEqual(past(run, 10.5));
    expect(past(run, 10.5).signals.map((s) => s.signal.id)).toEqual(["s:start"]);
    for (let t = 10.01 + LIFE_SECONDS; t < 40; t += 0.5) expect(past(run, t).signals).toEqual([]);
    expect(past(run, 20).holds.get("code")?.activity).toBe("working");
  });
  it("marks a cancelled run and ends its work", () => {
    const run = aRun({ state: "cancelled", finished_at: 130, updated_at: 130, spans: [span("s", "coder", "step", 110, 130, "cancelled")] });
    expect(signalsOf(run).at(-1)).toMatchObject({ kind: "sweep", title: "Workflow cancelled" });
    expect(past(run, 131).holds.size).toBe(0);
  });
  it("says what is missing when a region is inspected", () => {
    const run = aRun({ origin: "demo", spans: [span("c", "coder", "call", 10, null, "inference", { detail: { model: "m" } })] }), m = past(run, 14);
    const seen = inspect("code", m, { run, state: null, slot: undefined, draft: undefined, answer: undefined, recent: m.signals });
    expect(seen.rows.find(([k]) => k === "Source")![1]).toBe("None");
    const talk = inspect("talk", m, { run: null, state: null, slot: undefined, draft: { status: "generating", model: "m", limit: null, since: 10, first: null, pieces: 3 }, answer: undefined, recent: [] });
    expect(talk.rows.find(([k]) => k === "Tokens per second")).toEqual(["Tokens per second", "Not reported", true]);
    expect(talk.rows.find(([k]) => k === "Request running for")![1]).toBe("4.0s");
  });
  it("names every model event with its source", () => expect(modelSignals([event(1, "m", "failed")])[0]).toMatchObject({ tone: "bad", source: "Model state, test load" }));
});
