import { useState } from "react";
import { useRunState } from "../lib/hooks";
import { clock, count, duration, words } from "../lib/format";
import { number, segments, spanFailed, spanLabel, text, type AgentState, type RunState, type Segment } from "../lib/run";
import { useStore } from "../store";
import type { Run, Span } from "../types";
import { ACTIVITY_NAMES } from "./quality";

const WINDOWS = [["All", 0], ["1 min", 60], ["15 s", 15]] as const;

/** Time spent waiting for a person can be hours; it does not stretch the axis. */
export function domain(run: Run, s: RunState, window: number): [number, number] {
  const start = run.origin === "demo" ? 0 : run.started_at ?? run.created_at;
  const work = s.spans.filter((x) => x.kind !== "wait"), last = Math.max(start + 1, ...work.map((x) => Math.min(x.end ?? s.at, s.at)));
  const end = last + (last - start) * 0.05;
  return [window ? Math.max(start, end - window) : start, end];
}

export function Timeline({ run }: { run: Run }) {
  const s = useRunState(run)!, [window, setWindow] = useState(0), [picked, pick] = useState<string | null>(null), selected = useStore((x) => x.selected);
  const [from, to] = domain(run, s, window), at = (t: number) => ((t - from) / (to - from)) * 100;
  const lanes = s.agents.filter((a) => a.reached && a.agent.iteration === null && a.agent.parent !== null);
  lanes.sort((a, b) => order(a) - order(b));
  const span = s.spans.find((x) => x.id === picked);
  return (
    <div className="timeline" data-testid="timeline">
      <div className="row spread wrap" style={{ padding: "8px 12px 0" }}>
        <div className="legend">{(["inference", "reviewing", "testing", "loading", "waiting"] as const).map((k) => <span key={k}><i className={`mark ${k}`} style={{ position: "static", width: 10, height: 8, minWidth: 0 }} />{ACTIVITY_NAMES[k]}</span>)}<span><i className="mark working failed" style={{ position: "static", width: 8, height: 6, minWidth: 0 }} />Failed</span></div>
        <div className="segmented" role="group" aria-label="Time shown">{WINDOWS.map(([name, w]) => <button key={name} aria-pressed={window === w} onClick={() => setWindow(w)}>{name}</button>)}</div>
      </div>
      <div className="rows scroll">
        {lanes.length === 0 && <p className="muted small">Nothing has run yet.</p>}
        {lanes.map((a) => (
          <div className="lane" key={a.agent.id}><span className="name clip" style={selected === a.agent.id ? { color: "var(--text)" } : {}}>{a.agent.name}</span>
            <div className="track">{s.spans.filter((x) => x.agent === a.agent.id).flatMap((x) => marks(x, s, a.agent).map((m, i) => {
              if (m.end < from || m.start > to) return null;
              const left = Math.max(at(m.start), 0), failed = spanFailed(x) && x.end !== null && x.end <= s.at;
              return <button key={`${x.id}-${i}`} className={`mark ${x.kind === "step" ? "step" : m.kind} ${failed ? "failed" : ""}`} style={{ left: `${left}%`, width: `${Math.max(Math.min(at(m.end), 100) - left, 0)}%` }}
                title={`${spanLabel(x)}: ${ACTIVITY_NAMES[m.kind]}, ${duration(m.end - m.start)}`} aria-label={`${a.agent.name}, ${spanLabel(x)}, ${duration(m.end - m.start)}${failed ? ", failed" : ""}`} onClick={() => pick(picked === x.id ? null : x.id)} />;
            }))}{at(s.at) <= 100 && <i className="playhead" style={{ left: `${at(s.at)}%` }} />}</div>
            <span className="total num">{duration(a.seconds)}</span></div>))}
        <div className="axis num" aria-hidden><span /><div>{[0, 0.25, 0.5, 0.75, 1].map((f) => <span key={f}>{duration(from - (run.origin === "demo" ? 0 : run.started_at ?? run.created_at) + (to - from) * f)}</span>)}</div><span /></div>
        {span && <SpanDetail span={span} at={s.at} />}
        <EventLog run={run} state={s} />
      </div>
    </div>);
}

/** Reviewers stand under their panel. */
const ROWS = ["triage", "requirements", "planner", "workspace", "reproduce", "coder", "support", "tests", "panel", "reviewer", "answer-review", "aggregator", "gate", "human"];
const order = (a: AgentState) => ROWS.indexOf(a.agent.kind === "reviewer" && a.agent.parent === "panel" ? "reviewer" : a.agent.id);

/** A failed call after an earlier one is a retry; the ring marks the failure and both stay visible. */
const marks = (x: Span, s: RunState, agent: AgentState["agent"]): Segment[] => segments(x, agent, s.at);

function SpanDetail({ span: x, at }: { span: Span; at: number }) {
  const d = x.detail, done = x.end !== null && x.end <= at, route = d.route as { reasons?: string[]; target?: string; replaces?: string } | null | undefined;
  const facts = [["Result", done ? words(x.status) : "Running"], ["Duration", duration((done ? x.end! : at) - x.start)], ["Model", text(d.model)], ["Queue wait", done && number(d.queue_seconds) !== null ? duration(number(d.queue_seconds)) : null],
    ["Loading", done && number(d.load_seconds) !== null ? duration(number(d.load_seconds)) : null], ["Tokens in and out", done && x.kind === "call" ? `${count(number(d.input_tokens))} / ${count(number(d.output_tokens))}` : null],
    ["Chosen because", route?.reasons?.length ? route.reasons.map((r) => words(r)).join(", ") : null], ["Tests", done ? text(d.summary) : null], ["Error", done ? text(d.error) : null]].filter((f): f is [string, string] => !!f[1]);
  return <div className="note" style={{ marginTop: 10 }}><strong>{spanLabel(x)}</strong><dl className="facts" style={{ marginTop: 4, justifyContent: "start" }}>{facts.map(([k, v]) => <div key={k} style={{ display: "contents" }}><dt>{k}</dt><dd style={{ textAlign: "left" }}>{v}</dd></div>)}</dl></div>;
}

function EventLog({ run, state }: { run: Run; state: RunState }) {
  return (
    <section style={{ marginTop: 14 }}><h3 className="small muted" style={{ fontWeight: 500, marginBottom: 6 }}>Events</h3>
      <ul className="small" style={{ display: "grid", gap: 3 }}>{state.events.slice(-60).reverse().map((e) => (
        <li key={e.id} style={{ display: "grid", gridTemplateColumns: "62px minmax(0, 1fr)", gap: 10 }}><span className="faint num">{run.origin === "demo" ? duration(e.at) : clock(e.at)}</span><span className={e.level === "error" ? "bad" : e.level === "warning" ? "warn" : "muted"} style={{ overflowWrap: "anywhere" }}>{e.message}</span></li>))}</ul></section>);
}
