import { ListFilter, Workflow, X } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Dot } from "../components";
import { modeLabel, words } from "../lib/format";
import { isActive, isFiltered, matches, NO_FILTER, type RunFilter, type StateFilter } from "../lib/filter";
import { go, useStore, type Page } from "../store";
import type { RunHead } from "../types";
import { Item, Nothing, Title } from "./items";

const LIMIT = 100;
const DOTS: Record<string, string> = { running: "inference", queued: "waiting", awaiting_approval: "person", approved: "ok", answered: "ok" };
const STATES: [StateFilter, string][] = [["all", "Any state"], ["attention", "Needs attention"], ["active", "Active"], ["finished", "Finished"]];

export function WorkflowList() {
  const runs = useStore((s) => s.runs), page = useStore((s) => s.page), filter = useStore((s) => s.filter), [open, setOpen] = useState(false);
  const shown = runs.filter((r) => matches(r, filter)), filtered = isFiltered(filter);
  const waiting = shown.filter((r) => r.state === "awaiting_approval"), active = shown.filter((r) => isActive(r) && r.state !== "awaiting_approval"), done = shown.filter((r) => !isActive(r));
  const group = (title: string, list: RunHead[]) => list.length > 0 && <><Title>{title}</Title>{list.slice(0, LIMIT).map((r) => <RunItem key={r.id} r={r} page={page} />)}{list.length > LIMIT && <Nothing>{list.length - LIMIT} more. Narrow the filter to see them.</Nothing>}</>;
  return (
    <>
      <Title action={<button className="icon-button" aria-label="Filter workflows" title="Filter workflows" aria-expanded={open || filtered} aria-pressed={open || filtered} onClick={() => { if (filtered) useStore.setState({ filter: NO_FILTER }); setOpen(!(open || filtered)); }}>{open || filtered ? <X size={13} /> : <ListFilter size={13} />}</button>}>Workflows</Title>
      {(open || filtered) && <Filters runs={runs} filter={filter} />}
      {filtered && <p className="faint small" role="status" style={{ padding: "2px 8px" }}>{shown.length} of {runs.length} shown</p>}
      {runs.length === 0 && <Nothing>None yet</Nothing>}
      {group("Waiting for you", waiting)}{group("Active", active)}{group("Done", done)}
    </>);
}

function Filters({ runs, filter }: { runs: RunHead[]; filter: RunFilter }) {
  const set = (change: Partial<RunFilter>) => useStore.setState({ filter: { ...filter, ...change } });
  const projects = [...new Set(runs.map((r) => r.project))].sort(), modes = [...new Set(runs.map((r) => r.mode ?? "unknown"))].sort();
  return (
    <div className="filters" role="search" aria-label="Workflow filter">
      <input type="text" aria-label="Title or number" placeholder="Title or number" value={filter.text} onChange={(e) => set({ text: e.target.value })} />
      <select aria-label="State" value={filter.state} onChange={(e) => set({ state: e.target.value as StateFilter })}>{STATES.map(([v, name]) => <option key={v} value={v}>{name}</option>)}</select>
      <Choice name="Project" all="Any project" value={filter.project} options={projects.map((p) => [p, p])} set={(project) => set({ project })} />
      <Choice name="Mode" all="Any models" value={filter.mode} options={modes.map((m) => [m, modeLabel(m === "unknown" ? null : m)])} set={(mode) => set({ mode })} />
    </div>);
}
const Choice = ({ name, all, value, options, set }: { name: string; all: string; value: string; options: string[][]; set: (v: string) => void }) => (
  <select aria-label={name} value={value} onChange={(e) => set(e.target.value)}><option value="">{all}</option>{options.map(([v, label]) => <option key={v} value={v}>{label}</option>)}</select>);

/** Waiting for the computer and waiting for a person are said in words, not by a dot alone. */
function RunItem({ r, page }: { r: RunHead; page: Page }): ReactNode {
  const said = r.state === "running" ? words(r.step ?? "running") : words(r.state);
  return <Item icon={isActive(r) ? <Dot kind={DOTS[r.state] ?? "failed"} active={r.state === "running"} /> : <Workflow size={14} />} current={page.kind === "run" && page.id === r.id}
    onClick={() => go({ kind: "run", id: r.id })} meta={r.state === "awaiting_approval" ? `#${r.id}` : said} title={`#${r.id} ${r.title}: ${words(r.state)}${r.error ? `. ${r.error}` : ""}`}>{r.title}</Item>;
}
