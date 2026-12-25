import { ArrowUp, FolderPlus, MessageSquare, Paperclip, Play, Square, Workflow, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { askToAdd, askToUpdate, hasWindow, onProject } from "../lib/host";
import { attempt, chosenProject, ensureTalk, loadTalk, sendChat, setMode, setSettings, startRun, useStore } from "../store";
import type { Attachment } from "../types";

const MAX_FILE_BYTES = 200_000;
const NO_FILES: Attachment[] = [];
const ROLES = [["coder", "Coder"], ["reviewer_a", "Reviewer A"], ["reviewer_b", "Reviewer B"]] as const;

export function DemoComposer() {
  return (
    <div className="composer"><textarea disabled aria-label="Message" placeholder="The demonstration plays a fixed, invented workflow and takes no input." />
      <div className="tools"><span className="grow" /><button className="button primary" onClick={() => setMode("live")}>Switch to Live</button></div></div>);
}

/** Two separate modes. Chat never runs anything; only Workflow, started with its own button, does. */
export function Composer({ talk, streaming }: { talk: string | null; streaming: boolean }) {
  const kind = useStore((s) => s.compose), setKind = (compose: "chat" | "workflow") => useStore.setState({ compose }), [busy, setBusy] = useState(false);
  return (
    <div className="composer">
      {/* both stay mounted, so switching keeps the text */}
      <div hidden={kind !== "chat"}><Chat talk={talk} streaming={streaming} /></div><div hidden={kind !== "workflow"}><Task busy={busy} setBusy={setBusy} /></div>
      <div className="tools" style={{ position: "relative", borderTop: "1px solid var(--line)" }}>
        <div className="segmented" role="group" aria-label="What to do with the text">
          <button aria-pressed={kind === "workflow"} onClick={() => setKind("workflow")}><Workflow size={13} />Workflow</button>
          <button aria-pressed={kind === "chat"} onClick={() => setKind("chat")}><MessageSquare size={13} />Chat</button></div>
        <span className="faint small">{kind === "chat" ? "Chat only. Nothing you or the model writes here is run." : "Runs code in the chosen project. Changes wait for your approval."}</span>
      </div>
    </div>);
}

function Chat({ talk, streaming }: { talk: string | null; streaming: boolean }) {
  const [text, setText] = useState(""), [role, setRole] = useState("coder"), input = useRef<HTMLInputElement>(null);
  const files = useStore((s) => (talk ? s.talks[talk]?.attachments : undefined)) ?? NO_FILES, configured = useStore((s) => s.session?.configured ?? false);
  const send = async () => {
    const value = text.trim();
    if (!value || streaming) return;
    setText("");
    if (!(await sendChat(value, role, files.map((f) => f.id)))) setText((now) => now || value);
  };
  const attach = async (list: FileList) => {
    const chosen = [...list], id = await ensureTalk(chosen[0]?.name ?? "");
    if (!id) return;
    for (const file of chosen) await attempt(async () => {
      if (file.size > MAX_FILE_BYTES) throw new Error(`${file.name} is larger than 200 KB.`);
      const content = await file.text();
      if (content.includes("\0") || content.includes("\ufffd")) throw new Error(`${file.name} is not a text file. Only text can be attached.`);
      await api.attach(id, file.name, content);
    });
    await attempt(() => loadTalk(id));
  };
  return (
    <>
      {files.length > 0 && <div className="files">{files.map((f) => <span className="tag" key={f.id}><Paperclip size={11} />{f.name}<button aria-label={`Remove ${f.name}`} onClick={() => void attempt(() => api.detach(talk!, f.id).then(() => loadTalk(talk!)))}><X size={12} /></button></span>)}</div>}
      <textarea aria-label="Message" placeholder="Ask a question" value={text} maxLength={40_000} onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(); } }} />
      <div className="tools">
        <input ref={input} type="file" multiple hidden onChange={(e) => { if (e.target.files?.length) void attach(e.target.files); e.target.value = ""; }} />
        <button className="icon-button" aria-label="Attach text files" title="Attach text files" onClick={() => input.current?.click()}><Paperclip size={15} /></button>
        <ModelSelect role={role} setRole={setRole} /><span className="grow" />
        {streaming ? <button className="button" onClick={() => talk && void attempt(() => api.stop(talk))}><Square size={12} />Stop</button>
          : <button className="button primary" aria-label="Send message" disabled={!text.trim()} onClick={() => void send()}><ArrowUp size={15} />Send</button>}
      </div>
      {!configured && <p className="hint">No model is configured, so a message is saved but not answered. Start the server with <code>--config FILE</code> to use your local models.</p>}
    </>);
}

function ModelSelect({ role, setRole }: { role: string; setRole: (r: string) => void }) {
  const [targets, setTargets] = useState<Record<string, string>>({}), configured = useStore((s) => s.session?.configured ?? false);
  useEffect(() => { if (configured) void attempt(() => api.providers()).then((p) => p && setTargets(Object.fromEntries(p.targets.filter((t) => t.use === "primary").map((t) => [t.role, `${t.model} · ${t.provider}`])))); }, [configured]);
  if (!configured) return <select disabled aria-label="Model"><option>No model configured</option></select>;
  return <select aria-label="Model" value={role} onChange={(e) => setRole(e.target.value)}>{ROLES.map(([id, name]) => <option key={id} value={id}>{targets[id] ? `${targets[id]} (${name.toLowerCase()})` : name}</option>)}</select>;
}

const IN_WINDOW = "Available in the Windows program. From source: python -m systemfactory add-project <folder>";

function Task({ busy, setBusy }: { busy: boolean; setBusy: (b: boolean) => void }) {
  const session = useStore((s) => s.session), configured = !!session?.config && !session.config.problem;
  const [title, setTitle] = useState(""), [body, setBody] = useState(""), [sample, setSample] = useState("");
  const [models, setModels] = useState<"simulated" | "configured">("simulated"), [profile, setProfile] = useState("");
  const [adds, setAdds] = useState(false), [hidden, setHidden] = useState(""), feature = adds && !sample, ready = !feature || (models === "configured" && hidden.trim() !== "");
  const chosen = session?.samples.find((s) => s.key === sample), projects = session?.projects ?? [];
  const remembered = useStore(chosenProject), setOther = (id: string) => setSettings({ project: id });
  const current = chosen ? projects.find((p) => p.id === chosen.project) : remembered;
  const project = current?.id ?? "";
  const picked = useRef(sample); picked.current = sample;
  useEffect(() => onProject((id) => { if (id && picked.current) { setSample(""); setTitle(""); setBody(""); } }), []); // a sample belongs to its own project; the app selects the new one
  const choose = (key: string) => { const s = session?.samples.find((x) => x.key === key); setSample(key); if (s) { setTitle(s.title); setBody(s.body); setOther(s.project); } };
  const start = async () => {
    setBusy(true);
    const done = await startRun({ mode: models, ...(chosen ? { sample } : { title: title.trim(), body, project, ...(feature ? { held_back: hidden } : {}) }), profile: models === "configured" ? profile || session?.config?.profile || null : null, throttle_ms: models === "simulated" ? 400 : 0 });
    setBusy(false);
    if (done) { setTitle(""); setBody(""); setSample(""); setHidden(""); setAdds(false); }
  };
  return (
    <>
      <input className="title" type="text" aria-label="Task title" placeholder="What should be fixed or built?" maxLength={200} value={title} onChange={(e) => { setTitle(e.target.value); setSample(""); }} />
      <textarea aria-label="Task description" placeholder="Describe the behaviour you see and what you expect. An example that can be run helps." maxLength={20_000} value={body} onChange={(e) => { setBody(e.target.value); setSample(""); }} />
      {feature && <><textarea aria-label="Checks that no agent sees" className="mono small" style={{ borderTop: "1px solid var(--line)" }} maxLength={8000} value={hidden} onChange={(e) => setHidden(e.target.value)}
        placeholder={">>> from shopcart.cart import price_label\n>>> price_label(12.5)\n'$12.50'"} />
        <p className="hint">Put examples like these into the description too: the agents work from those. The checks here stay hidden from every agent and decide at the end. Use other values, one call of a function each.{models === "simulated" && " A feature needs configured models."}</p></>}
      {current?.own && body.trim() !== "" && !body.includes(">>>") && <p className="hint">Add an example that can be run: a line with <code>&gt;&gt;&gt;</code> and a call of your code, and below it the correct result. Without one the workflow stops, because nothing could prove the change.</p>}
      <div className="tools">
        <label className="row small"><input type="checkbox" checked={feature} onChange={(e) => { setAdds(e.target.checked); setSample(""); }} />New feature</label>
        <select aria-label="Sample task" value={sample} onChange={(e) => choose(e.target.value)}><option value="">Sample tasks</option>{projects.map((p) => <optgroup key={p.id} label={p.id}>{session?.samples.filter((s) => s.project === p.id).map((s) => <option key={s.key} value={s.key}>{s.title}</option>)}</optgroup>)}</select>
        <select aria-label="Project" title={projects.find((p) => p.id === project)?.summary} value={project} onChange={(e) => { setOther(e.target.value); setSample(""); }}>{projects.map((p) => <option key={p.id} value={p.id}>{p.id}</option>)}</select>
        {current?.own ? <button className="button quiet" disabled={!hasWindow()} title={hasWindow() ? "Copy the folder again, or remove the project from the list" : IN_WINDOW} onClick={() => askToUpdate(project)}>Update</button> : null}
        <button className="button quiet" disabled={!hasWindow()} title={hasWindow() ? "Work on a Python project of yours" : IN_WINDOW} onClick={askToAdd}><FolderPlus size={13} />Add project</button>
        <select aria-label="Models" value={models} onChange={(e) => setModels(e.target.value as typeof models)}><option value="simulated">Simulated models</option><option value="configured" disabled={!configured}>{configured ? "Configured models" : session?.config?.problem ? "Configuration has a problem" : "Configured models (none loaded)"}</option></select>
        <div className="segmented" role="group" aria-label="Profile" title={models === "simulated" ? "Profiles choose between configured models" : undefined}>{["economy", "balanced", "quality"].map((p) =>
          <button key={p} disabled={models === "simulated"} aria-pressed={models === "configured" && (profile || session?.config?.profile) === p} onClick={() => setProfile(p)}>{p[0]!.toUpperCase() + p.slice(1)}</button>)}</div>
        <span className="grow" /><button className="button primary" disabled={busy || !title.trim() || !ready} onClick={() => void start()}><Play size={13} />Start workflow</button>
      </div>
    </>);
}
