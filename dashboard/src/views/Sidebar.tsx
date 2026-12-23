import { BarChart3, Boxes, FolderGit2, MessageSquare, Pencil, PlugZap, Plus, Settings2, Trash2, Workflow } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Dot } from "../components";
import { useFocus, useRunState, useTick } from "../lib/hooks";
import { ago, words } from "../lib/format";
import { go, now, removeTalk, renameTalk, setMode, useStore, type Page } from "../store";
import type { ConversationHead, Run, RunHead } from "../types";
import type { AgentState } from "../lib/run";
import { ACTIVITY_NAMES } from "../live/quality";

const PAGES = [["models", "Models", Boxes], ["providers", "Providers", PlugZap], ["benchmarks", "Benchmarks", BarChart3], ["settings", "Settings", Settings2]] as const;
export const isActive = (r: { state: string }) => ["queued", "running", "awaiting_approval"].includes(r.state);
export const stateDot = (state: string) => ({ running: "inference", queued: "waiting", awaiting_approval: "person", approved: "ok", answered: "ok" })[state] ?? "failed";

export function Sidebar() {
  useTick(15_000);
  const { mode, page, conversations, runs, session, demo } = useStore(), run = useFocus();
  const active = runs.filter(isActive), done = runs.filter((r) => !isActive(r));
  return (
    <aside className="sidebar" aria-label="Navigation">
      <div className="top">
        <div className="workspace"><FolderGit2 size={16} className="muted" /><div className="grow"><div className="clip" style={{ fontWeight: 550 }}>{mode === "demo" ? demo?.project ?? "…" : session?.project ?? "…"}</div><div className="faint small">{mode === "demo" ? "Invented project" : "Managed repository"}</div></div>
          <button className="icon-button" disabled aria-label="Add a repository, planned for M5.1" title="Adding repositories is planned for M5.1"><Plus size={15} /></button></div>
        <button className="button" onClick={() => { if (mode === "demo") setMode("live"); go({ kind: "conversation", id: null }); }}><Plus size={15} />New conversation</button>
      </div>
      <div className="scroll">
        {mode === "demo" ? <><Title>Demonstration</Title><Item icon={<Dot kind="person" />} current={page.kind === "conversation"} onClick={() => go({ kind: "conversation", id: null })}>{demo?.title ?? "Loading"}</Item></> : <>
          <Title>Conversations</Title>
          {conversations.length === 0 && <Nothing>None yet</Nothing>}
          {conversations.map((c) => <Talk key={c.id} c={c} page={page} />)}
          <Title>Active workflows</Title>
          {active.length === 0 && <Nothing>None running</Nothing>}
          {active.map((r) => <RunItem key={r.id} r={r} page={page} />)}
          {done.length > 0 && <Title>Finished workflows</Title>}
          {done.slice(0, 100).map((r) => <RunItem key={r.id} r={r} page={page} />)}
        </>}
        {run && <AgentTree run={run} />}
      </div>
      <nav aria-label="Application">{PAGES.map(([kind, name, Icon]) => <Item key={kind} icon={<Icon size={15} />} current={page.kind === kind} onClick={() => go({ kind })}>{name}</Item>)}</nav>
    </aside>);
}
const Title = ({ children }: { children: ReactNode }) => <h2 className="side-title">{children}</h2>;
const Nothing = ({ children }: { children: ReactNode }) => <p className="faint small" style={{ padding: "2px 8px" }}>{children}</p>;

function Item({ icon, current, onClick, meta, title, children }: { icon: ReactNode; current: boolean; onClick: () => void; meta?: string; title?: string; children: ReactNode }) {
  return <button className="item" aria-current={current ? "page" : undefined} title={title} onClick={onClick}>{icon}<span className="clip">{children}</span>{meta && <span className="meta num">{meta}</span>}</button>;
}
const RunItem = ({ r, page }: { r: RunHead; page: Page }) => (
  <Item icon={isActive(r) ? <Dot kind={stateDot(r.state)} active={r.state === "running"} /> : <Workflow size={14} />} current={page.kind === "run" && page.id === r.id} onClick={() => go({ kind: "run", id: r.id })} meta={isActive(r) ? `#${r.id}` : words(r.state)} title={`#${r.id} ${r.title}: ${words(r.state)}`}>{r.title}</Item>);

function Talk({ c, page }: { c: ConversationHead; page: Page }) {
  const [state, set] = useState<"" | "rename" | "delete">(""), [title, setTitle] = useState(c.title);
  if (state === "rename") return <form style={{ padding: "2px 4px" }} onSubmit={(e) => { e.preventDefault(); if (title.trim()) void renameTalk(c.id, title.trim()); set(""); }}><input type="text" autoFocus aria-label="Conversation name" maxLength={120} style={{ width: "100%" }} value={title} onChange={(e) => setTitle(e.target.value)} onBlur={() => set("")} onKeyDown={(e) => { if (e.key === "Escape") set(""); }} /></form>;
  if (state === "delete") return <div className="item"><span className="clip grow">Delete “{c.title}”?</span><button className="bad small" onClick={() => void removeTalk(c.id)}>Delete</button><button className="small" onClick={() => set("")}>Keep</button></div>;
  return (
    <div className="item-row"><Item icon={<MessageSquare size={14} />} current={page.kind === "conversation" && page.id === c.id} onClick={() => go({ kind: "conversation", id: c.id })} meta={ago(c.updated_at, now())}>{c.title}</Item>
      <span className="tools"><button className="icon-button" aria-label={`Rename ${c.title}`} onClick={() => { setTitle(c.title); set("rename"); }}><Pencil size={13} /></button><button className="icon-button" aria-label={`Delete ${c.title}`} onClick={() => set("delete")}><Trash2 size={13} /></button></span></div>);
}

function AgentTree({ run }: { run: Run }) {
  const s = useRunState(run)!, selected = useStore((x) => x.selected);
  const branch = (parent: string | null): ReactNode => s.agents.filter((a) => a.agent.parent === parent).map((a) => (
    <li key={a.agent.id}><AgentItem a={a} selected={selected === a.agent.id} />{s.agents.some((x) => x.agent.parent === a.agent.id) && <ul className="tree">{branch(a.agent.id)}</ul>}</li>));
  return <><Title>Agents</Title><ul>{branch(null)}</ul></>;
}
const AgentItem = ({ a, selected }: { a: AgentState; selected: boolean }) => (
  <button className={`item ${a.reached ? "" : "unreached"}`} style={{ minHeight: 26, fontSize: 12 }} aria-pressed={selected} onClick={() => useStore.setState({ selected: selected ? null : a.agent.id, view: "network" })}>
    <Dot kind={a.activity !== "idle" ? a.activity : a.outcome === "none" ? "waiting" : a.outcome} active={a.activity !== "idle"} /><span className="clip">{a.agent.name}</span><span className="visually-hidden">{a.activity !== "idle" ? ACTIVITY_NAMES[a.activity] : !a.reached ? "Not started" : a.outcome === "failed" ? "Failed" : "Finished"}</span></button>);
