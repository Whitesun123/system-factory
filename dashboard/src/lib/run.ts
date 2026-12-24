/** What a run looked like at a moment. Live, replayed and demonstration runs all pass through here, so every view
 *  agrees and nothing later than the moment is shown. */
import { words } from "./format";
import type { Agent, Diff, Iteration, Message, Receipt, Review, Run, RunEvent, Span } from "../types";

export type Activity = "idle" | "waiting" | "loading" | "inference" | "reviewing" | "testing" | "working" | "person";
export type Outcome = "none" | "ok" | "failed";
export interface AgentState {
  agent: Agent; activity: Activity; outcome: Outcome; reached: boolean; seconds: number | null; calls: number;
  tokens: number | null; current: Span | null; tokensPerSecond: number | null;
}
export interface RunState {
  at: number; state: string; over: boolean; agents: AgentState[]; byId: Map<string, AgentState>; messages: Message[];
  spans: Span[]; events: RunEvent[]; iterations: Iteration[]; reviews: Review[]; diffs: Diff[]; receipts: Receipt[]; activity: Activity;
  tokens: number | null; tests: number;
}
export interface Segment { kind: Exclude<Activity, "idle">; start: number; end: number }

const FAILED = new Set(["failed", "failure", "request_changes", "error", "timed out", "provider_failure", "timeout",
  "malformed", "invalid_response", "context_limit", "resource_exhaustion", "unavailable", "uncertain", "blocked", "cancelled"]);
const ORDER: Activity[] = ["inference", "reviewing", "testing", "loading", "working", "waiting", "person", "idle"];

export const isFailed = (status: string | null): boolean => status !== null && FAILED.has(status);
/** The reproduction test is meant to fail before the fix: that is the evidence of the defect. */
const expectedToFail = (s: Span) => s.kind === "test" && s.agent === "reproduce" && !/suite/i.test(s.label);
/** Tests are recorded by purpose: a file, the suite, or a check taken from a review. */
export const spanLabel = (s: Span): string => s.kind !== "test" ? words(s.label) : s.label === "suite" ? "Full suite" : s.label.startsWith("probe:") ? "Check from a review" : s.label.includes("/") ? s.label : words(s.label);
export const spanFailed = (s: Span): boolean => !expectedToFail(s) && (s.kind === "call" ? !["ok", "waiting", "inference"].includes(s.status) : isFailed(s.status));
export const number = (value: unknown): number | null => (typeof value === "number" && Number.isFinite(value) ? value : null);
export const text = (value: unknown): string | null => (typeof value === "string" && value !== "" ? value : null);

/** The recorded range, extended to `now` while the run can still change. */
export function range(run: Run, now: number): [number, number] {
  const start = run.origin === "demo" ? 0 : run.created_at;
  if (run.length !== undefined) return [start, run.length];
  const moving = run.state === "queued" || run.state === "running";
  const last = Math.max(start + 1, run.finished_at ?? 0, ...run.events.map((e) => e.at), ...run.spans.map((s) => s.end ?? s.start));
  return [start, moving ? Math.max(last, now) : last];
}

/** When a call's model was loading and when it was ready. System Factory loads before it sends the request; a server
 *  that loads by itself does so after the request arrived. */
export function callTimes(span: Span): { queued: number; ready: number; load: number | null } {
  const cap = (t: number) => Math.min(t, span.end ?? Infinity), sent = number(span.detail.sent_seconds), load = number(span.detail.load_seconds);
  const queued = cap(span.start + (number(span.detail.queue_seconds) ?? 0));
  if (span.detail.managed === true) return { queued, ready: sent !== null ? cap(Math.max(span.start + sent, queued)) : span.end ?? queued, load };
  return { queued, ready: cap((sent !== null ? span.start + sent : queued) + (load ?? 0)), load };
}

/** Phases inside a span, only from reported durations. Without them the call is one inference block. */
export function segments(span: Span, agent: Agent | undefined, until: number): Segment[] {
  const end = Math.min(span.end ?? until, until);
  if (end < span.start) return [];
  const active = agent?.kind === "reviewer" ? "reviewing" : "inference";
  if (span.kind === "test") return [{ kind: "testing", start: span.start, end }];
  if (span.kind === "review") return [{ kind: "reviewing", start: span.start, end }];
  if (span.kind === "wait") return [{ kind: "person", start: span.start, end }];
  if (span.kind !== "call") return [{ kind: "working", start: span.start, end }];
  if (span.status === "waiting") return [{ kind: "waiting", start: span.start, end }];
  const out: Segment[] = [], { queued, ready, load } = callTimes(span);
  let at = span.start;
  for (const [kind, until] of [["waiting", queued], ["loading", load ? ready : at]] as const) {
    if (until <= at || at >= end) continue;
    out.push({ kind, start: at, end: Math.min(until, end) });
    at = until;
  }
  if (at < end || out.length === 0) out.push({ kind: active, start: Math.min(at, end), end });
  return out;
}

const openAt = (span: Span, at: number) => span.start <= at && (span.end === null || span.end > at);

export function stateAt(run: Run, at: number): RunState {
  const agents = new Map(run.agents.map((a) => [a.id, a]));
  const spans = run.spans.filter((s) => s.start <= at);
  const messages = run.messages.filter((m) => m.at <= at);
  const reviews = run.reviews.filter((r) => r.at <= at);
  const iterations = run.iterations.filter((i) => (i.started_at ?? 0) <= at).map((i) => iterationAt(i, run, at));
  const list = run.agents.filter((a) => a.since === null || a.since <= at).map((a) => agentAt(a, run, agents, spans, messages, at));
  const calls = spans.filter((s) => s.kind === "call" && s.end !== null && s.end <= at);
  const known = calls.map((s) => number(s.detail.input_tokens) !== null && number(s.detail.output_tokens) !== null);
  const last = Math.max(run.updated_at, run.finished_at ?? 0);
  const waiting = spans.some((s) => s.kind === "wait" && openAt(s, at));
  const over = at >= last || waiting;
  return {
    at, over, state: waiting ? "awaiting_approval" : over ? run.state : at < (run.started_at ?? Infinity) ? "queued" : pausedAt(spans, at) ? "not_running" : "running",
    agents: list, byId: new Map(list.map((a) => [a.agent.id, a])), messages, spans, iterations, reviews,
    events: run.events.filter((e) => e.at <= at), diffs: run.diffs.filter((d) => d.at <= at), receipts: (run.receipts ?? []).filter((r) => r.at <= at),
    activity: ORDER.find((x) => list.some((a) => a.activity === x)) ?? "idle",
    // a sum with an unreported part is not a total
    tokens: calls.length === 0 ? 0 : known.every(Boolean) ? calls.reduce((n, s) => n + tokensOf(s), 0) : null,
    tests: spans.filter((s) => s.kind === "test" && s.end !== null && s.end <= at).length,
  };
}

/** Between two attempts a run can be blocked or queued for long. That state was not recorded, only that nothing ran. */
const PAUSE_SECONDS = 5;
const pausedAt = (spans: Span[], at: number) => { const steps = spans.filter((s) => s.kind === "step"); return steps.length > 0 && steps.every((s) => s.end !== null && s.end < at - PAUSE_SECONDS); };

const tokensOf = (s: Span) => (number(s.detail.input_tokens) ?? 0) + (number(s.detail.output_tokens) ?? 0);

function iterationAt(i: Iteration, run: Run, at: number): Iteration {
  const tested = run.spans.filter((s) => s.kind === "step" && s.iteration === i.n && s.label === "testing" && s.end !== null && s.end <= at);
  const decided = i.finished_at !== null && i.finished_at <= at;
  return { ...i, checks: decided || tested.length > 0 ? i.checks : [],
    ...(decided ? {} : { decision: null, reason: null, blocking: null, status: "active", feedback: [], finished_at: null }) };
}

function agentAt(agent: Agent, run: Run, agents: Map<string, Agent>, spans: Span[], messages: Message[], at: number): AgentState {
  const session = agent.iteration !== null && agent.parent !== null;
  const mine = spans.filter((s) => (session ? s.agent === agent.parent && s.iteration === agent.iteration : s.agent === agent.id));
  const open = mine.filter((s) => openAt(s, at));
  const phases = open.flatMap((s) => segments(s, agents.get(session ? agent.parent! : agent.id), at).slice(-1)
    .map((p) => (s.kind === "step" ? { ...p, kind: stepActivity(s, agent) } : p)));
  const specific = open.some((s) => s.kind !== "step") ? phases.filter((_, i) => open[i]!.kind !== "step") : phases;
  let activity = ORDER.find((x) => specific.some((p) => p.kind === x)) ?? "idle";
  if (agent.kind === "reviewer" && activity === "idle" && reviewOpen(agent, run, spans, at)) activity = "reviewing";
  const calls = mine.filter((s) => s.kind === "call" && s.end !== null && s.end <= at);
  const done = mine.filter((s) => s.end !== null && s.end <= at);
  const decisive = done.filter((s) => s.kind === (agent.kind === "reviewer" ? "review" : "step")).at(-1) ?? done.at(-1);
  const counted = calls.every((s) => number(s.detail.input_tokens) !== null && number(s.detail.output_tokens) !== null);
  const root = agent.parent === null;
  return {
    agent, activity: root ? (openRun(run, at) ? "working" : "idle") : activity,
    outcome: activity !== "idle" || !decisive ? "none" : spanFailed(decisive) ? "failed" : "ok",
    reached: root || mine.length > 0 || messages.some((m) => m.to === agent.id),
    seconds: root ? null : union(mine.map((s) => [s.start, Math.min(s.end ?? at, at)])),
    calls: calls.length, tokens: calls.length > 0 && counted ? calls.reduce((n, s) => n + tokensOf(s), 0) : null,
    tokensPerSecond: number(calls.at(-1)?.detail.tokens_per_second),
    current: open.find((s) => s.kind !== "step") ?? open[0] ?? null,
  };
}

const stepActivity = (s: Span, agent: Agent): Exclude<Activity, "idle"> =>
  s.label === "testing" || s.label === "reproduce" ? "testing" : agent.kind === "human" ? "person" : "working";

const openRun = (run: Run, at: number) => run.spans.some((s) => s.kind === "step" && openAt(s, at));

/** A review is recorded when it ends. Until then the open review step shows that it is under way. */
function reviewOpen(agent: Agent, run: Run, spans: Span[], at: number): boolean {
  const step = spans.find((s) => s.kind === "step" && s.label === "review" && openAt(s, at));
  // a real reviewer's calls are recorded from the start, and one model answers after the other: no call, not its turn yet
  if (step && /real/.test(agent.execution ?? "") && !spans.some((s) => s.kind === "call" && s.agent === agent.id && s.start >= step.start)) return false;
  return !!step && !run.reviews.some((r) => r.agent === agent.id && r.iteration === step.iteration && r.at <= at);
}

function union(ranges: [number, number][]): number {
  let total = 0, end = -Infinity;
  for (const [a, b] of [...ranges].sort((x, y) => x[0] - y[0])) {
    if (b > end) total += b - Math.max(a, end);
    end = Math.max(end, b);
  }
  return total;
}

/** The last finished call that reported something, for the inference figures. */
export function lastCall(state: RunState): Span | null {
  return state.spans.filter((s) => s.kind === "call" && s.end !== null && s.end <= state.at).sort((a, b) => a.end! - b.end!).at(-1) ?? null;
}
