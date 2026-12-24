import { FileDiff, Link2 } from "lucide-react";
import { useEffect, useRef } from "react";
import { CodeBlock } from "../components";
import { words } from "../lib/format";
import { toHash, type Spot } from "../lib/route";
import type { RunState } from "../lib/run";
import { attempt, look, useStore } from "../store";
import type { Receipt, Run } from "../types";

/** What the evidence says, apart from what a reviewer said. */
const STATES: Record<string, string> = {
  confirmed: "Confirmed by running the check", deterministic: "Found by a fixed rule", unsupported: "Not supported by a requirement",
  conflicting: "Conflicting results", unverified: "Not verified", invalid: "Check refused, not run", passed: "Check passed" };
export const stateName = (state: string) => STATES[state] ?? words(state);

export interface Shown {
  id: string; iteration: number; title: string; severity: string; by: string; file: string | null; line: number | null;
  detail?: string | null | undefined; suggestion?: string | null | undefined; states: string[]; checks: string[]; probe?: string | null | undefined;
}

/** The place shown inside this workflow, if the address or a button names one. */
export function useSpot(run: Run): Spot | null {
  return useStore((s) => (run.origin === "demo" || (s.page.kind === "run" && s.page.id === run.id) ? s.spot : null));
}

export function FindingView({ run, state, f }: { run: Run; state: RunState; f: Shown }) {
  const spot = useSpot(run), here = spot?.view === "finding" && spot.finding === f.id && spot.iteration === f.iteration, box = useRef<HTMLDivElement>(null);
  useEffect(() => { if (here) { box.current?.scrollIntoView({ block: "center" }); box.current?.focus({ preventScroll: true }); } }, [here, spot]);
  const receipts = state.receipts.filter((r) => f.checks.includes(r.check_id)), first = receipts.find((r) => r.iteration === f.iteration) ?? null;
  const later = receipts.filter((r) => r !== first && (r.iteration > f.iteration || r.step === "quality_gate"));
  const place: Spot = { iteration: f.iteration, finding: f.id, view: "finding" };
  const states = f.states.length ? f.states : first ? [first.state] : [];
  return (
    <div className={`finding ${f.severity} ${here ? "here" : ""}`} ref={box} tabIndex={-1} role="group" aria-label={f.title}>
      <strong>{f.title}</strong>
      <span className="faint small">{[words(f.severity), f.by, f.file && `${f.file}${f.line ? `:${f.line}` : ""}`].filter(Boolean).join(" · ")}</span>
      {f.detail && <span className="muted">{f.detail}</span>}
      {states.length > 0 && <span className="row wrap">{states.map((s) => <span key={s} className={`tag state-${s}`}>{stateName(s)}</span>)}</span>}
      {first && <CheckResult r={first} />}
      {f.probe && !first && <CodeBlock title="Check that must pass" text={f.probe}>{f.probe}</CodeBlock>}
      {later.length > 0 && <span className="small muted">Run again: {later.map((r) => `${r.step === "quality_gate" ? "quality gate" : `iteration ${r.iteration}`}, ${stateName(r.state).toLowerCase()}`).join("; ")}.</span>}
      {f.suggestion && <span className="small muted">Suggested: {f.suggestion}</span>}
      <span className="row">{f.file && state.diffs.some((d) => d.iteration === f.iteration) && <button className="button quiet" onClick={() => look(run, { ...place, view: "change" })}><FileDiff size={13} />Show in the change</button>}
        {run.origin !== "demo" && <LinkButton run={run} spot={place} />}</span>
    </div>);
}

function LinkButton({ run, spot }: { run: Run; spot: Spot }) {
  const copy = () => { const url = new URL(location.href); url.searchParams.set("mode", "live"); url.hash = toHash({ kind: "run", id: run.id }, spot).slice(1); void attempt(() => navigator.clipboard.writeText(url.href).then(() => useStore.setState({ notice: "Link copied." }))); };
  return <button className="button quiet" onClick={copy}><Link2 size={13} />Copy link</button>;
}

/** What was run, where, for which requirement, and what came out. */
export function CheckResult({ r }: { r: Receipt }) {
  const facts = [["Check", r.call], ["Expected", r.expected], ["Requirement", r.requirement_ref ?? "None recorded"], ["Ran in", r.ran ? r.image ?? r.backend : "Not run"],
    ["Exit code", r.timed_out ? "Timed out" : r.exit_code === null ? null : String(r.exit_code)], ["Candidate", r.commit?.slice(0, 10)], ["Reason", r.ran ? null : r.reason]].filter((x): x is [string, string] => !!x[1]);
  return (
    <div className="check"><dl className="facts">{facts.map(([k, v]) => <div key={k} style={{ display: "contents" }}><dt>{k}</dt><dd className="mono">{v}</dd></div>)}</dl>
      {r.output && <CodeBlock title="What the check printed" text={r.output}>{r.output}</CodeBlock>}</div>);
}
