import { FileDiff } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Card, CodeBlock, Dot, Markdown } from "../components";
import { useRunState } from "../lib/hooks";
import { ACTIVITY_NAMES } from "../live/quality";
import { count, duration, modeLabel, NONE, words } from "../lib/format";
import { number, segments, spanFailed, spanLabel, text, type AgentState, type RunState } from "../lib/run";
import { act, isReplay, look, setSettings, useStore, writeComment } from "../store";
import type { Decision, Iteration, Review, Run, Span } from "../types";
import { DiffView, type Mark } from "./Diff";
import { FindingView, stateName, useSpot, type Shown } from "./Finding";

const BACKENDS: Record<string, string> = { docker: "Code runs in a container", appcontainer: "Code runs locked in by Windows", local: "Code runs as a process on this computer", auto: "Code runs in a container if Docker is available, else as a process on this computer" };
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
        {s.iterations.map((i) => <IterationCards key={i.n} run={run} iteration={i} state={s} last={i.n === s.iterations.length} />)}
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

const names = (s: RunState, sources: string[] | null) => (sources ?? []).map((id) => s.byId.get(`reviewer:${id}`)?.agent.name ?? words(id.replaceAll("-", " "))).join(", ");
const ofFeedback = (s: RunState, i: Iteration): Shown[] => i.feedback.map((f) => ({ ...f, iteration: i.n, by: names(s, f.sources), checks: f.check_ids }));
const ofReview = (r: Review, by: string): Shown[] => r.findings.map((f) => ({ id: f.id, iteration: r.iteration, title: f.title, severity: f.severity, by, file: f.file ?? null, line: f.line ?? null,
  detail: f.detail, suggestion: f.suggestion, states: [], checks: f.check_id ? [f.check_id] : [] }));

/** The line of this iteration's change that the shown finding or check is about, with the way back. */
function useMark(run: Run, s: RunState, i: Iteration): Mark | null {
  const spot = useSpot(run);
  if (spot?.iteration !== i.n || spot.view !== "change") return null;
  const all = [...ofFeedback(s, i), ...s.reviews.filter((r) => r.iteration === i.n).flatMap((r) => ofReview(r, ""))], f = all.find((x) => x.id === spot.finding);
  if (!f) return { file: null, line: null, title: `Change of iteration ${i.n}`, back: "Back to the tests", onBack: () => look(run, { iteration: i.n, view: "tests", finding: null }), of: spot };
  return { file: f.file, line: f.line, title: f.title, back: "Back to the finding", onBack: () => look(run, { iteration: i.n, view: "finding", finding: f.id }), of: spot };
}

function IterationCards({ run, iteration: i, state: s, last }: { run: Run; iteration: Iteration; state: RunState; last: boolean }) {
  const spot = useSpot(run), here = spot?.iteration === i.n ? spot : null, mark = useMark(run, s, i), items = ofFeedback(s, i);
  const reviews = s.reviews.filter((r) => r.iteration === i.n);
  const coder = s.byId.get(`coder#${i.n}`), tests = s.byId.get(`tests#${i.n}`);
  const diff = s.diffs.filter((d) => d.iteration === i.n).at(0);
  const reviewing = s.agents.filter((a) => a.agent.kind === "reviewer" && (reviews.some((r) => r.agent === a.agent.id) || (last && a.activity !== "idle")));
  const checks = own(s, "aggregator", i.n).filter((x) => x.kind === "test");
  return (
    <>
      <div className="iteration">Iteration {i.n}{i.decision && <span>{i.decision === "revise" ? "sent back for revision" : words(i.decision)}</span>}</div>
      {coder && <Card title={`Coder, session ${i.n}`} dot={coder.activity !== "idle" ? coder.activity : coder.outcome} active={coder.activity !== "idle"} tone={coder.outcome} open={last} reveal={mark?.of}
        note={<>{coder.calls > 0 && `${count(coder.tokens)} tokens · `}{duration(coder.seconds)}</>}>
        {i.summary && diff && <p className="muted">{i.summary}</p>}
        <Work spans={own(s, "coder", i.n)} at={s.at} />
        {diff && <DiffView diff={diff} mark={mark} />}
      </Card>}
      {tests && <Card title="Tests" dot={tests.activity !== "idle" ? tests.activity : tests.outcome} active={tests.activity !== "idle"} tone={tests.outcome} open={tests.outcome === "failed"} reveal={here?.view === "tests" ? here : null}
        note={i.checks.length > 0 ? `${i.checks.filter((c) => c.ok).length} of ${i.checks.filter((c) => c.ok !== null).length} checks passed` : words(tests.activity)}>
        <TestResults run={run} iteration={i} shown={here?.view === "tests" ? here : null} change={!!diff} />
        <Work spans={own(s, "tests", i.n)} at={s.at} />
      </Card>}
      {reviewing.length > 0 && <div className="pair">{reviewing.map((a) => <ReviewCard key={a.agent.id} run={run} state={s} a={a} review={reviews.find((r) => r.agent === a.agent.id)} />)}</div>}
      {(i.feedback.length > 0 || checks.some(spanFailed)) && <Card title="Feedback for the coder" dot="failed" tone="failed" open={last || i.decision === "revise"} reveal={here?.view === "finding" && items.some((f) => f.id === here.finding) ? here : null} note={`${i.feedback.length || checks.length} to fix`}>
        {items.map((f) => <FindingView key={f.id} run={run} state={s} f={f} />)}
        <Work spans={checks} at={s.at} />
        {i.reason && <p className="muted small">{i.reason}</p>}
      </Card>}
    </>);
}

/** The deterministic results of an iteration, and the way to the change they are about. */
function TestResults({ run, iteration: i, shown, change }: { run: Run; iteration: Iteration; shown: object | null; change: boolean }) {
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => { if (shown) { button.current?.scrollIntoView({ block: "center" }); button.current?.focus({ preventScroll: true }); } }, [shown]);
  if (i.checks.length === 0) return null;
  return (
    <><ul className="lines small">{i.checks.map((c) => <li key={c.name}><Dot kind={c.ok === null ? "waiting" : c.ok ? "ok" : "failed"} /><span className="clip" title={c.note ?? undefined}>{c.name}{c.note && <span className="faint"> · {c.note}</span>}</span><span className={c.ok === false ? "bad" : "faint"}>{c.ok === null ? "Not run" : c.ok ? "Passed" : "Failed"}</span></li>)}</ul>
      {change && <div className="row"><button ref={button} className="button quiet" onClick={() => look(run, { iteration: i.n, view: "change", finding: null })}><FileDiff size={13} />Show the change</button></div>}</>);
}

function ReviewCard({ run, state, a, review }: { run: Run; state: RunState; a: AgentState; review: Review | undefined }) {
  const bad = review !== undefined && review.verdict !== "approve", spot = useSpot(run);
  const wanted = spot?.view === "finding" && review?.iteration === spot.iteration && review.findings.some((f) => f.id === spot.finding) ? spot : null;
  const own = review ? state.receipts.filter((r) => r.review_id === review.id && !review.findings.some((f) => f.check_id === r.check_id)) : [];
  return (
    <Card title={a.agent.name} dot={review ? (bad ? "failed" : "ok") : a.activity} active={!review} tone={bad ? "failed" : ""} open={bad} reveal={wanted} note={review ? words(review.verdict) : words(a.activity)}>
      {review && <><p>{review.summary}</p>{ofReview(review, a.agent.name).map((f) => <FindingView key={f.id} run={run} state={state} f={f} />)}
        {own.length > 0 && <div className="small"><span className="muted">Other checks this reviewer asked for</span><ul className="lines">{own.map((r, k) => (
          <li key={k}><Dot kind={r.state === "passed" ? "ok" : r.state === "confirmed" ? "failed" : "waiting"} /><span className="clip mono" title={r.reason ?? undefined}>{r.call ?? r.reason ?? r.check_id}</span><span className="faint">{stateName(r.state)}</span></li>))}</ul></div>}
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
  const replay = useStore((x) => isReplay(x, run)), sha = run.decision?.artifact_sha256 ?? null, first = useRef(sha);
  if (first.current === null) first.current = sha;
  if (!s.over || s.state === "queued" || s.state === "running") return null;
  if (s.state === "awaiting_approval") return <Approval key={run.decision?.artifact_sha256} run={run} decision={run.decision} replay={replay} changed={first.current !== sha} />;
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

function Approval({ run, decision, replay, changed }: { run: Run; decision: Decision | null; replay: boolean; changed: boolean }) {
  const actor = useStore((s) => s.settings.actor);
  const live = useStore((s) => s.connection === "live"), connected = useStore((s) => s.connection === "live" && s.synced);
  const written = useStore((s) => s.comments[run.id]), comment = written?.text ?? "", sha = decision?.artifact_sha256 ?? null;
  const older = !!comment && written?.sha !== sha;
  const [sure, setSure] = useState<"approve" | "reject" | null>(null), [busy, setBusy] = useState(false);
  const demo = run.origin === "demo", locked = demo || replay;
  const problems = decision?.problems ?? ["No frozen result was recorded."];
  const allowed = (action: "approve" | "reject") => !busy && connected && !!actor.trim() && run.actions.includes(action) && (action === "reject" || problems.length === 0);
  const decide = async (action: "approve" | "reject") => { setBusy(true); await act(run.id, action, sha, comment); setBusy(false); setSure(null); };
  return (
    <Card title="Your decision is needed" dot="person" tone="decide" open note="Nothing is delivered without approval">
      {decision && <DecisionContent d={decision} />}
      {changed && <p className="note warn">The result changed after you opened this page. Read it again before you decide. Your comment was kept.</p>}
      {!changed && older && <p className="note warn">Your comment was written for an earlier result. Change it if it no longer fits.</p>}
      {!!decision?.withheld_lines && <p className="note warn">{decision.withheld_lines} {decision.withheld_lines === 1 ? "line is" : "lines are"} missing from the change above, because the text looks like a private key. Read the change on its branch before you decide.</p>}
      {problems.map((p) => <p key={p} className="bad">{p}</p>)}
      {decision?.artifact_sha256 && <p className="faint small">This decision applies to result <span className="mono" title={decision.artifact_sha256}>{decision.artifact_sha256.slice(0, 16)}</span> only.</p>}
      {locked ? <><p className="note warn">{demo ? "This is the demonstration, so there is nothing to approve. Switch to Live to decide on a real workflow." : "You are viewing a replay. Return to live to decide."}</p><div className="row"><button className="button primary" disabled>Approve</button><button className="button danger" disabled>Reject</button></div></> : <>
        <div className="row wrap">
          <label className="grow"><span className="visually-hidden">Your name</span><input type="text" style={{ width: "100%" }} placeholder="Your name (recorded with the decision)" maxLength={80} value={actor} onChange={(e) => setSettings({ actor: e.target.value })} /></label>
          <label className="grow"><span className="visually-hidden">Comment</span><input type="text" style={{ width: "100%" }} placeholder="Comment (optional)" maxLength={2000} value={comment} onChange={(e) => writeComment(run.id, e.target.value, sha)} /></label>
        </div>
        <div className="row wrap">
          {/* "Go back" takes the place of the button just pressed, and a double click never confirms */}
          {sure ? <><button className="button" autoFocus onClick={() => setSure(null)}>Go back</button>
            <button className={`button ${sure === "approve" ? "primary" : "danger"}`} disabled={busy || !allowed(sure)} onClick={(e) => { if (e.detail <= 1) void decide(sure); }}>{sure === "approve" ? "Confirm approval" : "Confirm rejection"}</button></>
            : <><button className="button primary" disabled={!allowed("approve")} onClick={() => setSure("approve")}>Approve</button>
              <button className="button danger" disabled={!allowed("reject")} onClick={() => setSure("reject")}>Reject</button></>}
          {live && !connected && <span className="faint small">Reading the current state.</span>}
          {!live && <span className="warn small">Not connected. This page may be out of date, so nothing can be decided now.</span>}
          {connected && !actor.trim() && <span className="faint small">Enter your name to decide.</span>}
        </div></>}
    </Card>);
}
