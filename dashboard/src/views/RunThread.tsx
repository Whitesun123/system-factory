import { useState } from "react";
import { Card, CodeBlock, DiffView, Dot, Markdown } from "../components";
import { useRunState } from "../lib/hooks";
import { ACTIVITY_NAMES } from "../live/quality";
import { count, duration, modeLabel, NONE, words } from "../lib/format";
import { number, segments, spanFailed, spanLabel, text, type AgentState, type RunState } from "../lib/run";
import { act, isReplay, setSettings, useStore } from "../store";
import type { Decision, Iteration, Review, Run, Span } from "../types";

const BACKENDS: Record<string, string> = { docker: "Code runs in a container", local: "Code runs as a process on this computer", auto: "Code runs in a container if Docker is available, else as a process on this computer" };
const PREPARATION = ["triage", "requirements", "planner", "workspace", "reproduce"];

export function RunThread({ run, task = true }: { run: Run; task?: boolean }) {
  const s = useRunState(run)!;
  const prepared = PREPARATION.map((id) => s.byId.get(id)).filter((a): a is AgentState => !!a?.reached);
  return (
    <>
      {task && <div className="bubble"><strong>{run.title}</strong><Markdown>{run.body}</Markdown></div>}
      <div className="row small"><span className="tag">{modeLabel(run.mode)}</span>{BACKENDS[run.execution ?? ""] && <span className="faint">{BACKENDS[run.execution ?? ""]}</span>}</div>
      <div className="steps">
        {s.state === "queued" && <Card dot="waiting" title="Queued" note={modeLabel(run.mode)} />}
        {prepared.length > 0 && <Preparation agents={prepared} state={s} />}
        {s.iterations.map((i) => <IterationCards key={i.n} iteration={i} state={s} last={i.n === s.iterations.length} />)}
        {["gate", "support", "answer-review"].map((id) => s.byId.get(id)).map((a) => a?.reached && <AgentCard key={a.agent.id} a={a} state={s} />)}
        <Outcome run={run} state={s} />
      </div>
    </>);
}

function Preparation({ agents, state }: { agents: AgentState[]; state: RunState }) {
  const active = agents.find((a) => a.activity !== "idle"), failed = agents.some((a) => a.outcome === "failed");
  return (
    <Card title="Preparation" dot={active ? active.activity : failed ? "failed" : "ok"} active={!!active} tone={failed ? "failed" : ""}
      note={active ? active.agent.name : `${agents.length} steps · ${duration(agents.reduce((n, a) => n + (a.seconds ?? 0), 0))}`}>
      {agents.map((a) => (
        <div key={a.agent.id}><div className="row"><Dot kind={a.activity !== "idle" ? a.activity : a.outcome} active={a.activity !== "idle"} /><strong>{a.agent.name}</strong><span className="faint small num">{duration(a.seconds)}</span>{a.outcome === "failed" && <span className="bad small">Failed</span>}</div>
          <Work spans={own(state, a.agent.id, null)} at={state.at} /></div>))}
    </Card>);
}

const own = (s: RunState, agent: string, n: number | null) => s.spans.filter((x) => x.agent === agent && x.iteration === n && x.kind !== "step");

function IterationCards({ iteration: i, state: s, last }: { iteration: Iteration; state: RunState; last: boolean }) {
  const reviews = s.reviews.filter((r) => r.iteration === i.n);
  const coder = s.byId.get(`coder#${i.n}`), tests = s.byId.get(`tests#${i.n}`);
  const diff = s.diffs.filter((d) => d.iteration === i.n).at(0);
  const reviewing = s.agents.filter((a) => a.agent.kind === "reviewer" && (reviews.some((r) => r.agent === a.agent.id) || (last && a.activity !== "idle")));
  const checks = own(s, "aggregator", i.n).filter((x) => x.kind === "test");
  return (
    <>
      <div className="iteration">Iteration {i.n}{i.decision && <span>{i.decision === "revise" ? "sent back for revision" : words(i.decision)}</span>}</div>
      {coder && <Card title={`Coder, session ${i.n}`} dot={coder.activity !== "idle" ? coder.activity : coder.outcome} active={coder.activity !== "idle"} tone={coder.outcome} open={last}
        note={<>{coder.calls > 0 && `${count(coder.tokens)} tokens · `}{duration(coder.seconds)}</>}>
        {i.summary && diff && <p className="muted">{i.summary}</p>}
        <Work spans={own(s, "coder", i.n)} at={s.at} />
        {diff && <DiffView diff={diff} />}
      </Card>}
      {tests && <Card title="Tests" dot={tests.activity !== "idle" ? tests.activity : tests.outcome} active={tests.activity !== "idle"} tone={tests.outcome}
        note={i.checks.length > 0 ? `${i.checks.filter((c) => c.ok).length} of ${i.checks.filter((c) => c.ok !== null).length} checks passed` : words(tests.activity)}>
        <Work spans={own(s, "tests", i.n)} at={s.at} />
      </Card>}
      {reviewing.length > 0 && <div className="pair">{reviewing.map((a) => <ReviewCard key={a.agent.id} a={a} review={reviews.find((r) => r.agent === a.agent.id)} />)}</div>}
      {(i.feedback.length > 0 || checks.some(spanFailed)) && <Card title="Feedback for the coder" dot="failed" tone="failed" open={last || i.decision === "revise"} note={`${i.feedback.length || checks.length} to fix`}>
        {i.feedback.map((f, k) => <div key={k} className={`finding ${f.severity}`}><strong>{f.title}</strong>
          <span className="faint small">{[f.file, f.sources?.map((id) => s.byId.get(`reviewer:${id}`)?.agent.name ?? words(id.replaceAll("-", " "))).join(", ")].filter(Boolean).join(" · ")}</span>
          {f.probe && <CodeBlock title="Check that must pass" text={f.probe}>{f.probe}</CodeBlock>}</div>)}
        <Work spans={checks} at={s.at} />
        {i.reason && <p className="muted small">{i.reason}</p>}
      </Card>}
    </>);
}

function ReviewCard({ a, review }: { a: AgentState; review: Review | undefined }) {
  const bad = review !== undefined && review.verdict !== "approve";
  return (
    <Card title={a.agent.name} dot={review ? (bad ? "failed" : "ok") : a.activity} active={!review} tone={bad ? "failed" : ""} open={bad} note={review ? words(review.verdict) : words(a.activity)}>
      {review && <><p>{review.summary}</p>{review.findings.map((f, k) => (
        <div key={k} className={`finding ${f.severity}`}><strong>{f.title}</strong>{f.detail && <span className="muted">{f.detail}</span>}
          {f.file && <span className="faint small mono">{f.file}{f.line ? `:${f.line}` : ""}</span>}</div>))}
        <span className="faint small">Model: {review.model ?? NONE}</span></>}
    </Card>);
}

function AgentCard({ a, state }: { a: AgentState; state: RunState }) {
  const spans = state.spans.filter((x) => x.agent === a.agent.id && x.kind !== "step");
  return (
    <Card title={a.agent.name} dot={a.activity !== "idle" ? a.activity : a.outcome} active={a.activity !== "idle"} tone={a.outcome} note={a.activity !== "idle" ? "Running" : duration(a.seconds)}>
      {spans.length > 0 && <Work spans={spans} at={state.at} />}
    </Card>);
}

/** Model calls, tools and tests in the order they started. */
export function Work({ spans, at }: { spans: Span[]; at: number }) {
  if (spans.length === 0) return null;
  return <ul className="lines small">{spans.filter((x) => x.kind !== "review").map((x) => <WorkLine key={x.id} span={x} open={x.end === null || x.end > at} at={at} />)}</ul>;
}

function WorkLine({ span: x, open, at }: { span: Span; open: boolean; at: number }) {
  const [shown, show] = useState(false);
  const d = x.detail, failed = !open && spanFailed(x), output = text(d.output) ?? text(d.error) ?? text(d.result);
  const label = x.kind === "call" ? `${text(d.model) ?? "Model"} · ${x.label}` : x.kind === "tool" ? `${x.label}${text(d.path) ? ` · ${d.path}` : ""}` : spanLabel(x);
  const phase = open ? segments(x, undefined, at).at(-1)?.kind ?? "working" : "working";
  const facts = open ? ACTIVITY_NAMES[phase] : x.kind === "call" ? failed ? words(x.status) : `${count(number(d.input_tokens))} in · ${count(number(d.output_tokens))} out` : x.kind === "test" ? text(d.summary) ?? words(x.status) : words(x.status);
  return (
    <li><Dot kind={open ? phase : failed ? "failed" : "ok"} active={open} />
      <span className="clip" title={label}>{output && !open ? <button className="clip" style={{ maxWidth: "100%" }} aria-expanded={shown} onClick={() => show(!shown)}>{label}</button> : label}</span>
      <span className={`num ${failed ? "bad" : "faint"}`}>{facts} · {open || x.end === null ? "…" : duration(x.end - x.start)}</span>
      {shown && output && <div style={{ gridColumn: "2 / -1" }}><CodeBlock title={x.kind === "test" ? text(d.command) ?? "output" : "result"} text={output}>{output}</CodeBlock></div>}</li>);
}

function Outcome({ run, state: s }: { run: Run; state: RunState }) {
  const replay = useStore((x) => isReplay(x, run));
  if (!s.over || s.state === "queued" || s.state === "running") return null;
  if (s.state === "awaiting_approval") return <Approval key={run.decision?.artifact_sha256} run={run} decision={run.decision} replay={replay} />;
  const last = run.approvals.at(-1), bad = ["blocked", "failed", "rejected", "cancelled"].includes(s.state);
  return (
    <Card title={words(s.state)} dot={bad ? "failed" : "ok"} tone={bad ? "failed" : ""} open note={last ? `by ${last.actor}` : ""}>
      {run.error && <p>{run.error}</p>}{last?.comment && <p className="muted">{last.comment}</p>}
      {run.decision?.content && <DecisionContent d={run.decision} />}
      {!replay && run.actions.includes("retry") && <div className="row"><button className="button" onClick={() => void act(run.id, "retry")}>Retry</button></div>}
    </Card>);
}

function DecisionContent({ d }: { d: Decision }) {
  const isDiff = d.content?.startsWith("diff ") || d.content?.startsWith("--- ");
  return (
    <>
      {d.content && (isDiff ? <DiffView diff={{ title: "Final change", content: d.content, truncated: false }} /> : <Markdown>{d.content}</Markdown>)}
      {d.gate && <Card title="Quality gate checks" dot="ok" note={words(d.gate_status?.toLowerCase())}><pre className="scroll" style={{ whiteSpace: "pre-wrap" }}>{d.gate}</pre></Card>}
    </>);
}

function Approval({ run, decision, replay }: { run: Run; decision: Decision | null; replay: boolean }) {
  const actor = useStore((s) => s.settings.actor);
  const [comment, setComment] = useState(""), [sure, setSure] = useState<"approve" | "reject" | null>(null), [busy, setBusy] = useState(false);
  const demo = run.origin === "demo", locked = demo || replay;
  const problems = decision?.problems ?? ["No frozen result was recorded."];
  const allowed = (action: "approve" | "reject") => !busy && !!actor.trim() && run.actions.includes(action) && (action === "reject" || problems.length === 0);
  const decide = async (action: "approve" | "reject") => { setBusy(true); await act(run.id, action, decision?.artifact_sha256 ?? null, comment); setBusy(false); setSure(null); };
  return (
    <Card title="Your decision is needed" dot="person" tone="decide" open note="Nothing is delivered without approval">
      {decision && <DecisionContent d={decision} />}
      {problems.map((p) => <p key={p} className="bad">{p}</p>)}
      {decision?.artifact_sha256 && <p className="faint small">This decision applies to result <span className="mono" title={decision.artifact_sha256}>{decision.artifact_sha256.slice(0, 16)}</span> only.</p>}
      {locked ? <><p className="note warn">{demo ? "This is the demonstration, so there is nothing to approve. Switch to Live to decide on a real workflow." : "You are viewing a replay. Return to live to decide."}</p><div className="row"><button className="button primary" disabled>Approve</button><button className="button danger" disabled>Reject</button></div></> : <>
        <div className="row wrap">
          <label className="grow"><span className="visually-hidden">Your name</span><input type="text" style={{ width: "100%" }} placeholder="Your name (recorded with the decision)" maxLength={80} value={actor} onChange={(e) => setSettings({ actor: e.target.value })} /></label>
          <label className="grow"><span className="visually-hidden">Comment</span><input type="text" style={{ width: "100%" }} placeholder="Comment (optional)" maxLength={2000} value={comment} onChange={(e) => setComment(e.target.value)} /></label>
        </div>
        <div className="row wrap">
          {/* "Go back" takes the place of the button just pressed, and a double click never confirms */}
          {sure ? <><button className="button" autoFocus onClick={() => setSure(null)}>Go back</button>
            <button className={`button ${sure === "approve" ? "primary" : "danger"}`} disabled={busy || !allowed(sure)} onClick={(e) => { if (e.detail <= 1) void decide(sure); }}>{sure === "approve" ? "Confirm approval" : "Confirm rejection"}</button></>
            : <><button className="button primary" disabled={!allowed("approve")} onClick={() => setSure("approve")}>Approve</button>
              <button className="button danger" disabled={!allowed("reject")} onClick={() => setSure("reject")}>Reject</button></>}
          {!actor.trim() && <span className="faint small">Enter your name to decide.</span>}
        </div></>}
    </Card>);
}
