import { RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Markdown } from "../components";
import { api } from "../lib/api";
import { clock, count, gib, NONE, words } from "../lib/format";
import { attempt, setSettings, useStore, type Settings, refreshFacts } from "../store";
import type { ProviderState } from "../types";

const Page = ({ title, action, children }: { title: string; action?: ReactNode; children: ReactNode }) => (
  <main className="center"><div className="page scroll"><div className="column"><header className="row spread"><h1>{title}</h1>{action}</header>{children}</div></div></main>);

function useProviders() {
  const [state, set] = useState<ProviderState | null>(null), [busy, setBusy] = useState(false);
  const read = useCallback(async (check: boolean) => { setBusy(true); const p = await attempt(() => api.providers(check)); if (p) set(p); if (check) void refreshFacts(); setBusy(false); }, []);
  useEffect(() => { void read(false); }, [read]);
  const button = <button className="button" disabled={busy || !state?.config} onClick={() => void read(true)}><RefreshCw size={13} />{busy ? "Checking" : "Check now"}</button>;
  return { state, button };
}
const NoConfig = () => <div className="note">No model configuration is loaded. Start the server with <code>python -m systemfactory serve --config FILE</code>. Configurations are chosen on the command line, never from this page. An example is in <code>systemfactory/v2/config/local.example.json</code>.</div>;
const DemoNote = () => useStore((s) => s.mode) === "demo" ? <p className="note warn">This page shows your real configuration, not the demonstration.</p> : null;

export function Models() {
  const { state, button } = useProviders();
  return (
    <Page title="Models" action={button}><DemoNote />
      {state && !state.config && <NoConfig />}
      {state?.config && <><p className="muted">{words(state.config.profile)} profile. State is known only after a check, which reads the provider's model list and starts nothing.</p>
        <div className="table-wrap scroll"><table className="table"><thead><tr><th>Model</th><th>Role</th><th>Used as</th><th>Quantization</th><th>Context</th><th>Memory</th><th>State</th><th /></tr></thead>
          <tbody>{state.targets.map((t, i) => (
            <tr key={i}><td><strong>{t.model}</strong><div className="faint small">{t.provider}</div></td><td>{words(t.role)}</td><td>{words(t.use)}{t.reasons.length > 0 && <div className="faint small">when {t.reasons.map((r) => r.replaceAll("_", " ")).join(", ")}</div>}</td>
              <td>{t.observed?.quantization ?? t.quantization ?? NONE}</td><td className="num">{count(t.context_limit)}{t.observed?.context_tokens && t.observed.context_tokens !== t.context_limit && <div className="faint small">model: {count(t.observed.context_tokens)}</div>}</td>
              <td className="num">{t.memory_mib === null ? "Not measured" : `${gib(t.memory_mib)} GiB`}{t.memory_source && <div className="faint small">{words(t.memory_source)}</div>}</td><td>{t.observed ? words(t.observed.residency) : NONE}</td>
              <td><span className="row"><button className="button" disabled title="Planned for M4.3">Load</button><button className="button" disabled title="Planned for M4.3">Unload</button></span></td></tr>))}</tbody></table></div></>}
      <p className="note">Loading and unloading models from here is planned for M4.3. Until then, use your model server.</p>
    </Page>);
}

export function Providers() {
  const { state, button } = useProviders(), c = state?.config;
  return (
    <Page title="Providers" action={button}><DemoNote />
      {state && !c && <NoConfig />}
      {c && <><dl className="stats"><div><dt>Mode</dt><dd>{words(c.mode)}</dd></div><div><dt>Profile</dt><dd>{words(c.profile)}</dd></div><div><dt>Configuration</dt><dd className="mono" title={c.sha256}>{c.sha256.slice(0, 12)}</dd></div></dl>
        {c.problem && <p className="note warn">This configuration cannot be used: {c.problem}</p>}
        <div className="table-wrap scroll"><table className="table"><thead><tr><th>Provider</th><th>Address</th><th>Location</th><th>Receives source code</th><th>Credential</th><th>State</th></tr></thead><tbody>{state.providers.map((p) => (
          <tr key={p.id}><td><strong>{p.id}</strong><div className="faint small">{words(p.kind)}</div></td><td className="mono small">{p.endpoint}</td><td>{words(p.locality)}</td><td>{p.receives_source ? "Yes" : "No"}</td><td className="mono small">{p.credential ?? "None"}</td>
            <td>{p.observed ? <>{words(p.observed.status)} <span className="faint small num">{clock(p.observed.at)}</span>{p.observed.detail && <div className="faint small">{p.observed.detail}</div>}</> : "Not checked"}</td></tr>))}</tbody></table></div>
        {c.inactive.length > 0 && <div className="note"><strong>Configured but not used yet</strong><ul>{c.inactive.map((x) => <li key={x}>{x}</li>)}</ul></div>}
        <p className="faint small">Credentials are shown by the name of their environment variable. Their values never leave the server.</p></>}
    </Page>);
}

export function Benchmarks() {
  const [report, set] = useState<string | null | undefined>(undefined);
  useEffect(() => { void attempt(() => api.benchmarks()).then((r) => set(r?.report ?? null)); }, []);
  return <Page title="Benchmarks" action={<button className="button" disabled title="Planned for M7">Run a benchmark</button>}><p className="note">This is the recorded evaluation of version 1. It is history, not a measurement of the current models. New benchmarks are planned for M7.</p>{report ? <Markdown>{report}</Markdown> : <p className="muted">{report === undefined ? "Loading the report." : "No recorded report was found."}</p>}</Page>;
}

export function SettingsPage() {
  const s = useStore((x) => x.settings), session = useStore((x) => x.session);
  const choice = <K extends keyof Settings>(key: K, options: [Settings[K], string][]) => <div className="segmented" role="group">{options.map(([v, name]) => <button key={String(v)} aria-pressed={s[key] === v} onClick={() => setSettings({ [key]: v })}>{name}</button>)}</div>;
  return (
    <Page title="Settings"><div>
      <Field name="3D quality" note="Automatic draws less while a local model uses the GPU. Low resource always draws less and shows fewer particles.">{choice("quality", [["auto", "Automatic"], ["high", "High"], ["low", "Low resource"]])}</Field>
      <Field name="Neurons in the activity view" note="More neurons show more structure and use a little more GPU memory.">{choice("density", [["light", "8,000"], ["standard", "22,000"], ["dense", "40,000"]])}</Field>
      <Field name="Motion" note="Reduced motion stops rotation, pulses and transitions.">{choice("motion", [["system", "Follow Windows"], ["reduced", "Reduced"], ["full", "Full"]])}</Field>
      <Field name="Your name" note="Recorded with each approval or rejection."><input type="text" aria-label="Your name" maxLength={80} value={s.actor} onChange={(e) => setSettings({ actor: e.target.value })} /></Field>
      <Field name="Version" note=""><span className="num">{session?.version ?? NONE}</span></Field>
      <Field name="Classic dashboard" note="The previous interface stays available."><a href="/" style={{ color: "var(--accent-text)" }}>Open the classic dashboard</a></Field></div>
    </Page>);
}
const Field = ({ name, note, children }: { name: string; note: string; children: ReactNode }) => <div className="field"><div><strong>{name}</strong></div><div style={{ display: "grid", gap: 6, justifyItems: "start" }}>{children}<span className="faint small">{note}</span></div></div>;
