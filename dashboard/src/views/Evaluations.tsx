import { useEffect, useState, type ReactNode } from "react";
import { Markdown } from "../components";
import { api } from "../lib/api";
import type { ComparisonSide, EvaluationComparison, EvaluationHead, EvaluationSubject, EvaluationSummary, Rate, Spread } from "../types";
import { Page } from "./Pages";

const KIND: Record<string, string> = { "real-local": "Real local models", simulated: "Simulated, no model was asked", replay: "Recorded answers scored again, no model was asked" };
const COUNTS = ["planned", "completed", "failed", "skipped", "not_attempted", "escalated"] as const;
const words = (key: string) => { const text = key.replaceAll("_", " "); return text[0]!.toUpperCase() + text.slice(1); };
const rate = (r: Rate | undefined) => (r ? `${r.count} of ${r.of}` : "not recorded");
const time = (s: Spread | null) => (s ? `${s.median} s, 95% within ${s.p95} s (${s.of} reported)` : "not recorded");
const isWorkflow = (r: EvaluationHead) => r.readable && r.kind === "tasks";

interface Answer<T> { value: T | undefined; failed: string; again: () => void }

/** Asks whenever `key` changes, or again on request. An answer to an earlier question is dropped, and so is its failure. */
function useAnswer<T>(ask: () => Promise<T>, key: string): Answer<T> {
  const [turn, setTurn] = useState(0);
  const [answer, set] = useState<{ asked: string; value?: T; failed: string } | null>(null);
  const asked = `${key} ${turn}`;
  useEffect(() => {
    let current = true;
    ask().then((value) => { if (current) set({ asked, value, failed: "" }); },
      (e: unknown) => { if (current) set({ asked, failed: e instanceof Error ? e.message : String(e) }); });
    return () => { current = false; };
  }, [asked]); // `asked` names the question that `ask` puts
  const now = answer?.asked === asked ? answer : null;
  return { value: now?.value, failed: now?.failed ?? "", again: () => setTurn((n) => n + 1) };
}

/** Always mounted, so that a screen reader hears it change. */
function State({ of, loading, done }: { of: Answer<unknown>; loading: string; done: string }) {
  if (of.failed) return <p className="muted"><span role="status">{of.failed}</span> <button className="btn" onClick={of.again}>Try again</button></p>;
  return <p role="status" className={of.value === undefined ? "muted" : "visually-hidden"}>{of.value === undefined ? loading : done}</p>;
}

function Figures({ name, head, children }: { name: string; head: ReactNode[]; children: ReactNode }) {
  return <div className="table-wrap" tabIndex={0} role="group" aria-label={name}><table className="table figures"><caption className="visually-hidden">{name}</caption>
    <thead><tr><td />{head.map((h, i) => <th key={i} scope="col">{h}</th>)}</tr></thead><tbody>{children}</tbody></table></div>;
}

export function Evaluations() {
  const runs = useAnswer(() => api.evaluations(), "runs");
  const [open, setOpen] = useState("");
  const [other, setOther] = useState("");
  const list = runs.value ?? [], chosen = list.find((r) => r.run_id === open);
  // Run ids begin with their time. Only a later run of the same kind can be the "after" of a comparison.
  const later = chosen ? list.filter((r) => r.readable && r.run_id > open && isWorkflow(r) === isWorkflow(chosen)) : [];
  return <Page title="Evaluations">
    <h2>Runs</h2>
    <State of={runs} loading="Loading the runs." done={`${list.length} runs`} />
    {runs.value && (list.length === 0
      ? <p className="muted">There is no evaluation in this data directory. Start one with <code>python -m systemfactory evaluate run</code>.</p>
      : <><div className="table-wrap"><table className="table"><caption className="visually-hidden">Evaluation runs, the newest first</caption>
        <thead><tr><th scope="col">Run</th><th scope="col">What answered</th><th scope="col">Cases</th><td /></tr></thead><tbody>
          {list.map((r) => <Row key={r.run_id} run={r} open={open === r.run_id} onOpen={() => { setOpen(r.run_id); setOther(""); }} />)}</tbody></table></div>
        <button className="btn" onClick={runs.again}>Refresh</button></>)}
    {open && <Summary id={open} />}
    {later.length > 0 && <label className="field">Compare with a later run <select value={other} onChange={(e) => setOther(e.target.value)}>
      <option value="">Choose a run</option>{later.map((r) => <option key={r.run_id} value={r.run_id}>{r.run_id} {r.readable && r.label}</option>)}</select></label>}
    {open && other && <Comparison before={open} after={other} />}
    <Recorded />
  </Page>;
}

function Row({ run, open, onOpen }: { run: EvaluationHead; open: boolean; onOpen: () => void }) {
  if (!run.readable) return <tr><th scope="row">{run.run_id}</th><td colSpan={3}>{run.problems.join("; ")}</td></tr>;
  return <tr aria-current={open || undefined}><th scope="row">{run.label || words(run.kind)}<br /><small>{run.run_id}</small></th>
    <td>{KIND[run.execution] ?? run.execution}{run.problems.length > 0 && <><br /><small>{run.problems.join("; ")}</small></>}</td>
    <td>{run.cases} ({run.suite}){run.repetitions > 1 && ` × ${run.repetitions}`}</td>
    <td><button className="btn" aria-label={`Show run ${run.run_id}`} onClick={onOpen}>Show</button></td></tr>;
}

function Summary({ id }: { id: string }) {
  const answer = useAnswer<EvaluationSummary>(() => api.evaluation(id), id), s = answer.value;
  return <section aria-label="Selected run"><h2>{id}</h2><State of={answer} loading="Loading the run." done="The run is shown." />{s && <Details s={s} />}</section>;
}

function Details({ s }: { s: EvaluationSummary }) {
  const measures = Object.keys(s.subjects[0]?.verified ?? {}).filter((k) => k !== "escalations");
  const line = (title: string, pick: (x: EvaluationSubject) => string) => <tr key={title}><th scope="row">{title}</th>{s.subjects.map((x) => <td key={x.subject}>{pick(x)}</td>)}</tr>;
  const replay = s.execution === "replay", then = replay ? ", as recorded in the source" : "";
  return <>
    <p className="note">{KIND[s.execution] ?? s.execution}. {s.source && `Source: ${s.source}. `}{s.suite.cases} of {s.suite.size} cases of {s.suite.name} {s.suite.version}, {s.suite.held_out ? "all" : "not all"} held out.{s.subjects.some((x) => x.simulated) && " Simulated answers say nothing about a model."}</p>
    {s.problems.length > 0 && <ul aria-label="Problems of this run">{s.problems.map((p) => <li key={p}>{p}</li>)}</ul>}
    <Figures name="Results of the run" head={s.subjects.map((x) => <>{x.subject}{x.simulated && " (simulated)"}</>)}>
      {COUNTS.map((k) => line(words(k), (x) => String(x.counts[k])))}
      {measures.map((k) => line(words(k), (x) => rate(x.verified[k])))}
      {s.subjects.some((x) => x.raw) && measures.map((k) => line(`${words(k)}, before the checks were run`, (x) => rate(x.raw?.[k])))}
      {line(`Total time${then}`, (x) => time(x.latency.total))}
      {line(`Waiting for the model slot${then}`, (x) => time(x.latency.queue))}
      {line(`Output tokens per second${then}`, (x) => (x.decode_tokens_per_second ? `${x.decode_tokens_per_second.value} (${x.decode_tokens_per_second.of} reported)` : "not recorded"))}
    </Figures>
    <p className="muted">Peak GPU memory: {s.memory.peak_vram_mib === null ? "not recorded" : `${s.memory.peak_vram_mib} MiB`}</p>
    <h3>{s.kind === "tasks" ? "Offered for approval, but wrong" : "False approvals"}</h3>
    {s.false_approvals.length ? <ul>{s.false_approvals.map((f) => <li key={`${f.case} ${f.subject} ${f.repetition}`}>{f.case} ({f.category}), {f.subject}, repetition {f.repetition}</li>)}</ul> : <p className="muted">None among the completed trials.</p>}
  </>;
}

const side = (x: ComparisonSide) => <>{x.run_id}<br /><small>{KIND[x.execution] ?? x.execution}{x.simulated && x.execution !== "simulated" && ", simulated answers"}<br />{x.subject}, {x.completed} of {x.planned} completed</small></>;

function Comparison({ before, after }: { before: string; after: string }) {
  const answer = useAnswer<EvaluationComparison>(() => api.compareEvaluations(before, after), `${before} ${after}`), c = answer.value;
  return <section aria-label="Comparison"><h2>Comparison</h2><State of={answer} loading="Comparing." done="The comparison is shown." />{c && <>
    <p className="note">{c.shared} trials on {c.shared_cases} cases were completed in both runs. Different: {c.varied.join(", ") || "nothing that was recorded"}.</p>
    <Figures name="Both runs, on the trials that both completed" head={[side(c.before), side(c.after)]}>
      {c.results && Object.keys(c.results.before).map((k) => <tr key={k}><th scope="row">{words(k)}</th><td>{rate(c.results!.before[k])}</td><td>{rate(c.results!.after[k])}</td></tr>)}</Figures>
    <h3>Changed decisions</h3>
    {c.changes.length ? <ul>{c.changes.map((x) => <li key={`${x.case} ${x.repetition}`}>{x.case}, repetition {x.repetition}: {x.before} became {x.after} ({x.kind})</li>)}</ul> : <p className="muted">None among the shared trials.</p>}
    {c.lost.length > 0 && <><h3>Completed before, not after</h3><ul>{c.lost.map((x) => <li key={`${x.case} ${x.repetition}`}>{x.case}, repetition {x.repetition}: {x.reason ?? "no reason was recorded"}</li>)}</ul></>}
    <h3>Reasons against relying on it</h3>
    {c.against.length ? <ul>{c.against.map((a) => <li key={a}>{a}</li>)}</ul> : <p className="muted">None was found. Whether to change the configuration is your decision.</p>}</>}
  </section>;
}

function Recorded() {
  const answer = useAnswer(() => api.benchmarks(), "v1");
  return <><h2>Version 1</h2><p className="note">This is the recorded evaluation of version 1. It is history, not a measurement of the current models.</p>
    <State of={answer} loading="Loading the report." done="The report is shown." />
    {answer.value && (answer.value.report ? <Markdown>{answer.value.report}</Markdown> : <p className="muted">No recorded report was found.</p>)}</>;
}
