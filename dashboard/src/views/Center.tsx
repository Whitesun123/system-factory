import { ArrowDown, FileText, Pause, Play, Radio, Square } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Markdown, OriginBadge } from "../components";
import { useRunState, useTick } from "../lib/hooks";
import { count, duration, modeLabel, words } from "../lib/format";
import { range } from "../lib/run";
import { act, attempt, goLive, isReplay, loadRun, loadTalk, momentOf, now, seek, setSpeed, startRun, togglePlay, useStore, focusedRun } from "../store";
import type { ChatMessage, Run } from "../types";
import { Composer, DemoComposer } from "./Composer";
import { RunThread } from "./RunThread";

export function Center() {
  const mode = useStore((s) => s.mode), page = useStore((s) => s.page), demo = useStore((s) => s.demo), visit = useStore((s) => s.visit);
  if (mode === "demo") return demo ? <RunPage run={demo} /> : <Shell head={<h1>Demonstration</h1>}><p className="muted">Loading the demonstration.</p></Shell>;
  return page.kind === "run" ? <LiveRun key={page.id} id={page.id} /> : <Talk key={visit} id={page.kind === "conversation" ? page.id : null} />;
}

function LiveRun({ id }: { id: number }) {
  const run = useStore((s) => s.loaded[id]);
  return run ? <RunPage run={run} /> : <Shell head={<h1>Workflow #{id}</h1>}><p className="muted">Loading the workflow. <button className="button quiet" onClick={() => void attempt(() => loadRun(id))}>Try again</button></p></Shell>;
}

function RunPage({ run }: { run: Run }) {
  const s = useRunState(run)!, replay = useStore((x) => isReplay(x, run)), demo = run.origin === "demo";
  return (
    <Shell head={<><div className="grow"><h1 className="clip">{run.title}</h1><div className="faint small clip">{demo ? "" : `#${run.id} · `}{words(s.state)} · {modeLabel(run.mode)}{run.profile ? ` · ${words(run.profile)} profile` : ""}</div></div>
      <OriginBadge run={run} />{!replay && !demo && run.actions.includes("cancel") && <Cancel id={run.id} />}</>}
      dock={<><PlaybackBar run={run} />{demo && <DemoComposer />}</>}>
      <RunThread run={run} />
    </Shell>);
}

function Cancel({ id }: { id: number }) {
  const [sure, set] = useState(false);
  return sure ? <span className="row"><button className="button danger" onClick={(e) => { if (e.detail > 1) return; set(false); void act(id, "cancel"); }}>Cancel the workflow</button><button className="button quiet" autoFocus onClick={() => set(false)}>Keep it</button></span>
    : <button className="button quiet" onClick={() => set(true)}><Square size={12} />Cancel</button>;
}

export function PlaybackBar({ run }: { run: Run }) {
  useTick(200);
  const p = useStore((s) => (s.playback?.runId === run.id ? s.playback : null)), [start, end] = range(run, now()), at = momentOf(run), demo = run.origin === "demo";
  return (
    <div className="playback" role="group" aria-label={demo ? "Demonstration playback" : "Workflow replay"}>
      <button className="icon-button" aria-label={p?.playing ? "Pause" : demo ? "Play" : "Replay this workflow"} title={p?.playing ? "Pause" : demo ? "Play" : "Replay this workflow"} onClick={() => togglePlay(run)}>{p?.playing ? <Pause size={15} /> : <Play size={15} />}</button>
      <input type="range" aria-label="Moment shown" aria-valuetext={duration(Math.min(at, end) - start)} min={0} max={1000} value={Math.min(((at - start) / (end - start)) * 1000, 1000)} onChange={(e) => seek(run, start + ((end - start) * Number(e.target.value)) / 1000, false)} />
      <span className="faint small num">{duration(Math.min(at, end) - start)} / {duration(end - start)}</span>
      {p && <select aria-label="Playback speed" value={p.speed} style={{ height: 26 }} onChange={(e) => setSpeed(Number(e.target.value))}>{[0.25, 0.5, 1, 2, 4].map((x) => <option key={x} value={x}>{x}×</option>)}</select>}
      {!demo && p && <button className="button" style={{ height: 26 }} onClick={goLive}><Radio size={13} />Return to live</button>}
    </div>);
}

function Talk({ id }: { id: string | null }) {
  const latest = useStore(focusedRun), replayed = useStore((s) => (s.playback ? s.loaded[s.playback.runId] ?? null : null)), talk = useStore((s) => (id ? s.talks[id] : undefined)), draft = useStore((s) => (id ? s.drafts[id] : undefined));
  const messages = talk?.messages ?? [], orphan = !draft && messages.some((m) => m.status === "streaming");
  useEffect(() => { // an answer that another window started, or that outlived its connection
    if (!id || !orphan) return;
    const poll = setInterval(() => void loadTalk(id).catch(() => undefined), 1500);
    return () => clearInterval(poll);
  }, [id, orphan]);
  return (
    <Shell head={<><h1 className="grow clip">{talk?.title ?? "New conversation"}</h1><OriginBadge run={replayed ?? latest} /></>} dock={<Composer talk={id} streaming={!!draft || orphan} />}>
      {messages.length === 0 && !draft && <Start />}
      {messages.map((m) => m.role === "run" ? <LinkedRun key={m.id} id={m.workflow_id!} /> : m.role === "user" ? <Question key={m.id} m={m} /> : <Answer key={m.id} m={m} {...(m.status === "streaming" && draft ? { draft } : {})} />)}
    </Shell>);
}

function Start() {
  const session = useStore((s) => s.session), samples = session?.samples.filter((s) => s.project === session.project) ?? [], [busy, setBusy] = useState(false);
  const run = async (sample: string) => { setBusy(true); await startRun({ mode: "simulated", sample, throttle_ms: 400 }); setBusy(false); };
  return (
    <div className="empty" style={{ marginTop: "8vh" }}><h2>What should we work on?</h2><p>Describe a task below, or run a sample. Samples use simulated models with real tests and real Git commits.</p>
      <div className="starters">{samples.map((s) => <button key={s.key} disabled={busy} onClick={() => void run(s.key)}><strong>{s.title}</strong></button>)}</div></div>);
}

const Question = ({ m }: { m: ChatMessage }) => <div className="bubble"><Markdown>{m.content}</Markdown>{m.attachments.length > 0 && <div className="files" style={{ padding: "8px 0 0" }}>{m.attachments.map((f) => <span className="tag" key={f.id}><FileText size={11} />{f.name}</span>)}</div>}</div>;

const PROGRESS: Record<string, string> = { sending: "Sending", checking: "Checking the model", waiting: "Waiting for the GPU", reasoning: "The model is reasoning (not shown)", generating: "Answering" };
function Answer({ m, draft }: { m: ChatMessage; draft?: { text: string; status: string } }) {
  const text = draft ? draft.text : m.content, failed = m.status === "failed" || m.status === "interrupted";
  return (
    <article className="answer"><div className="by"><strong className="muted">{m.model ?? words(m.target)}</strong>
      <span className="num">{draft ? PROGRESS[draft.status] ?? words(draft.status) : m.status === "complete" ? `${count(m.output_tokens)} tokens · ${duration(m.seconds)}` : m.status === "stopped" ? "Stopped" : m.status === "cut_off" ? "Cut off at the output limit" : m.status === "streaming" ? "Answering" : ""}</span></div>
      {text && <Markdown>{text}</Markdown>}
      {failed && <p className="note warn">{m.status === "interrupted" ? "The server stopped before this answer was complete." : `Not answered. ${m.error ?? ""}`}</p>}</article>);
}

function LinkedRun({ id }: { id: number }) {
  const run = useStore((s) => s.loaded[id]), replay = useStore((s) => s.playback?.runId === id);
  useEffect(() => { if (!(id in useStore.getState().loaded)) void attempt(() => loadRun(id)); }, [id]);
  if (!run) return <p className="muted">Loading workflow #{id}.</p>;
  return <><RunThread run={run} /><div><PlaybackBar run={run} />{!replay && run.actions.includes("cancel") && <Cancel id={run.id} />}</div></>;
}

/** Follows new content until the person scrolls up. */
function Shell({ head, dock, children }: { head: ReactNode; dock?: ReactNode; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null), inner = useRef<HTMLDivElement>(null), spot = useStore((s) => s.spot), follow = useRef(spot === null), [away, setAway] = useState(false);
  useLayoutEffect(() => { if (spot) follow.current = false; }, [spot]); // a link points at one place: stay there
  useLayoutEffect(() => {
    const watch = new ResizeObserver(() => { if (follow.current && box.current) box.current.scrollTop = box.current.scrollHeight; });
    watch.observe(inner.current!);
    return () => watch.disconnect();
  }, []);
  const onScroll = () => { const b = box.current!; follow.current = b.scrollHeight - b.scrollTop - b.clientHeight < 80; setAway(!follow.current); };
  return (
    <main className="center"><header className="head">{head}</header>
      <div className="thread scroll" ref={box} onScroll={onScroll}><div className="column" ref={inner}>{children}</div></div>
      <div className="dock"><div className="column" style={{ position: "relative" }}>{away && <button className="icon-button glass" style={{ position: "absolute", right: 0, top: -40 }} aria-label="Go to the latest" onClick={() => { follow.current = true; box.current!.scrollTop = box.current!.scrollHeight; }}><ArrowDown size={15} /></button>}{dock}</div></div>
    </main>);
}
