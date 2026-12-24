import { ArrowUp, Plus, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import { count, usd, words } from "../lib/format";
import { attempt, refreshSession, useStore } from "../store";
import type { ConfigEdit, Configuration as Loaded, ConfigTarget } from "../types";
import { cloudEdit, CloudModels, draftOf } from "./CloudModels";
import { Page } from "./Pages";

const REASONS = [["unavailable", "the server is not available"], ["model_missing", "the model is missing"], ["rate_limited", "the server refuses for now"]] as const;
const PROFILES = ["economy", "balanced", "quality"];
type Config = NonNullable<Loaded["config"]>;
type Role = ConfigEdit["roles"][number];
const label = (t: ConfigTarget | undefined) => (t ? `${t.model} · ${t.provider} · ${t.price ? `${usd(t.price.input_microusd)} in, ${usd(t.price.output_microusd)} out` : `${count(t.context_limit)} context, ${count(t.max_output_tokens)} output`}` : "Unknown target");

/** Choose among the models of the operator's file and of the cloud providers that are switched on. Nothing here but a key test contacts a model or changes a running workflow. */
export function Configuration() {
  const [loaded, set] = useState<Loaded | null>(null), demo = useStore((s) => s.mode === "demo");
  const read = useCallback(async () => { const c = await attempt(() => api.configuration()); if (c) set(c); return !!c; }, []);
  useEffect(() => { void read(); }, [read]);
  return (
    <Page title="Configuration">
      {loaded && !loaded.config && <p className="note">No model configuration is loaded. Start the server with <code>python -m systemfactory serve --config FILE</code>.</p>}
      {loaded?.config && <Editor key={loaded.config.sha256} config={loaded.config} readOnly={demo ? "This is your real configuration, not the demonstration. Switch to Live to change it." : loaded.editable ? null : loaded.reason} reload={read} saved={(c) => { set(c); void refreshSession(); }} />}
    </Page>);
}

function Editor({ config, readOnly, reload, saved }: { config: Config; readOnly: string | null; reload: () => Promise<boolean>; saved: (c: Loaded) => void }) {
  const [profile, setProfile] = useState(config.profile), [roles, setRoles] = useState<Role[]>(() => config.roles.map(({ role, primary, fallbacks }) => ({ role, primary, fallbacks })));
  const [limits, setLimits] = useState<Record<string, string>>(() => Object.fromEntries(Object.entries(config.limits).map(([k, v]) => [k, String(v)])));
  const [review, setReview] = useState<{ field: string; before: string; after: string }[] | null>(null), [problem, setProblem] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const before = draftOf(config.cloud), [cloud, setCloud] = useState(before);
  const paid = config.cloud.vendors.filter((v) => cloud.vendors.includes(v.id)).flatMap((v) => v.models);
  const targets = [...config.targets, ...paid.filter((m) => !config.targets.some((t) => t.id === m.id))];
  const locked = readOnly !== null || busy, reviewers = roles.filter((r) => r.role.startsWith("reviewer")).map((r) => r.primary), model = (id: string) => targets.find((t) => t.id === id);
  const change = (work: () => void) => { work(); setReview(null); setProblem(null); };
  const edit = (): ConfigEdit => ({ base_sha256: config.sha256, profile, roles, limits: Object.fromEntries(Object.entries(limits).map(([k, v]) => [k, Number(v)])), cloud: cloudEdit(cloud, before) });
  const run = async (work: () => Promise<void>) => { setBusy(true); setProblem(null); try { await work(); } catch (e) { setProblem(e instanceof Error ? e.message : String(e)); setReview(null); } setBusy(false); };
  return (
    <>
      <p className="muted">These choices apply to workflows and chats started after saving. A workflow keeps the configuration it was started with.</p>
      {readOnly && <p className="note warn">Read only. {readOnly}</p>}
      <section><h2>Profile</h2><div className="segmented" role="group" aria-label="Profile">{PROFILES.map((p) => <button key={p} disabled={locked} aria-pressed={profile === p} onClick={() => change(() => setProfile(p))}>{words(p)}</button>)}</div></section>
      <CloudModels cloud={config.cloud} draft={cloud} locked={locked} reload={reload} set={(next) => change(() => setCloud(next))} />
      <section><h2>Models by role</h2>{roles.map((r, k) => <RoleFields key={r.role} role={r} targets={targets} locked={locked} set={(next) => change(() => setRoles(roles.map((x, i) => (i === k ? next : x))))} />)}
        {reviewers.length === 2 && model(reviewers[0]!)?.model === model(reviewers[1]!)?.model && <p className="note warn">Both reviewers use the same model. They still work separately, but they are likely to miss the same things.</p>}</section>
      <section><h2>Limits for one workflow</h2><div className="limits">{Object.entries(limits).map(([k, v]) => <label key={k}><span className="small muted">{words(k)}</span><input type="text" inputMode="numeric" pattern="[0-9]+" disabled={locked} value={v} onChange={(e) => change(() => setLimits({ ...limits, [k]: e.target.value }))} /></label>)}</div></section>
      {problem && <div className="note warn" role="alert">{problem} <button className="button quiet" onClick={() => void reload()}>Read it again</button></div>}
      {review && <section aria-label="What will change"><h2>{review.length ? "What will change" : "Nothing would change"}</h2>{review.length > 0 && <div className="table-wrap scroll"><table className="table"><thead><tr><th>Setting</th><th>Now</th><th>After saving</th></tr></thead><tbody>{review.map((c) => <tr key={c.field}><td>{words(c.field)}</td><td className="muted">{c.before}</td><td>{c.after}</td></tr>)}</tbody></table></div>}</section>}
      <div className="row"><button className="button" disabled={locked} onClick={() => void run(async () => setReview((await api.checkConfiguration(edit())).changes))}>Check the changes</button>
        <button className="button primary" disabled={locked || !review?.length} onClick={() => void run(async () => { saved(await api.saveConfiguration(edit())); useStore.setState({ notice: "Saved. New workflows use it." }); })}>Save</button></div>
      <p className="note">Other addresses, other models and the roles themselves are changed in the configuration file, not here.</p>
    </>);
}

function RoleFields({ role: r, targets, locked, set }: { role: Role; targets: ConfigTarget[]; locked: boolean; set: (r: Role) => void }) {
  const used = new Set([r.primary, ...r.fallbacks.map((f) => f.target)]), at = (id: string) => targets.find((t) => t.id === id)?.price != null, free = targets.filter((t) => !used.has(t.id) && (t.price !== null) === at(r.primary)), name = words(r.role);
  const fallback = (k: number, next: Partial<Role["fallbacks"][number]>) => set({ ...r, fallbacks: r.fallbacks.map((f, i) => (i === k ? { ...f, ...next } : f)) });
  const up = (k: number) => { const list = [...r.fallbacks]; [list[k - 1], list[k]] = [list[k]!, list[k - 1]!]; set({ ...r, fallbacks: list }); };
  return (
    <div className="field"><strong>{name}</strong><div className="stack">
      <select aria-label={`${name}: model`} disabled={locked} value={r.primary} onChange={(e) => set({ ...r, primary: e.target.value, fallbacks: r.fallbacks.filter((f) => f.target !== e.target.value && at(f.target) === at(e.target.value)) })}>{!targets.some((t) => t.id === r.primary) && <option value={r.primary} disabled>Choose a model: the provider of this one is switched off</option>}{targets.map((t) => <option key={t.id} value={t.id}>{label(t)}</option>)}</select>
      {r.fallbacks.map((f, k) => (
        <div className="fallback" key={f.target}><div className="row"><span className="faint small">Then</span><span className="clip grow">{label(targets.find((t) => t.id === f.target))}</span>
          {k > 0 && <button className="icon-button" disabled={locked} aria-label={`${name}: move fallback ${k + 1} up`} onClick={() => up(k)}><ArrowUp size={13} /></button>}
          <button className="icon-button" disabled={locked} aria-label={`${name}: remove fallback ${k + 1}`} onClick={() => set({ ...r, fallbacks: r.fallbacks.filter((_, i) => i !== k) })}><X size={13} /></button></div>
          <div className="row wrap small muted">when {REASONS.map(([id, text]) => <label key={id} className="row" style={{ gap: 5 }}><input type="checkbox" disabled={locked || (f.reasons.length === 1 && f.reasons[0] === id)} checked={f.reasons.includes(id)} onChange={(e) => fallback(k, { reasons: e.target.checked ? [...f.reasons, id] : f.reasons.filter((x) => x !== id) })} />{text}</label>)}</div></div>))}
      {free.length > 0 && <label className="row small muted"><Plus size={13} /><select aria-label={`${name}: add a fallback`} disabled={locked} value="" onChange={(e) => set({ ...r, fallbacks: [...r.fallbacks, { target: e.target.value, reasons: ["unavailable", "model_missing"] }] })}><option value="">Add a fallback</option>{free.map((t) => <option key={t.id} value={t.id}>{label(t)}</option>)}</select></label>}
    </div></div>);
}
