import { useState } from "react";
import { api } from "../lib/api";
import { usd } from "../lib/format";
import type { CloudEdit, CloudState, CloudVendor } from "../types";

/** What the person is about to choose. Amounts are text while they are typed. */
export interface CloudDraft { vendors: string[]; share: boolean; workflow: string; month: string }
const amount = (microusd: number, otherwise: string) => (microusd ? String(microusd / 1e6) : otherwise);
export function draftOf(cloud: CloudState): CloudDraft {
  const vendors = cloud.vendors.filter((v) => v.enabled).map((v) => v.id);
  return { vendors, share: vendors.length > 0, workflow: amount(cloud.max_cost_microusd, "2"), month: amount(cloud.max_month_cost_microusd, "20") };
}
/** The amount in millionths of a dollar, or an error that a person can act on. */
function microusd(text: string, name: string): number {
  const plain = text.trim(), value = Number(plain.replace(",", "."));
  if (!/^\d+([.,]\d+)?$/.test(plain) || /,\d{3}$/.test(plain) || value <= 0 || value > 1000) throw new Error(`${name}: enter an amount in US dollars above 0 and up to 1000.`);
  return Math.max(1, Math.round(value * 1e6));
}
export function cloudEdit(draft: CloudDraft, before: CloudDraft): CloudEdit | null {
  if (!draft.vendors.length && !before.vendors.length) return null;
  if (!draft.vendors.length) return { vendors: [], share_source: false, max_cost_microusd: 0, max_month_cost_microusd: 0 };
  return { vendors: draft.vendors, share_source: draft.share, max_cost_microusd: microusd(draft.workflow, "Limit for one workflow"), max_month_cost_microusd: microusd(draft.month, "Limit for a month") };
}

export function CloudModels({ cloud, draft, locked, set, reload }: { cloud: CloudState; draft: CloudDraft; locked: boolean; set: (d: CloudDraft) => void; reload: () => Promise<boolean> }) {
  const names = cloud.vendors.filter((v) => draft.vendors.includes(v.id)).map((v) => v.name).join(" and ");
  return (
    <section aria-label="Cloud models"><h2>Cloud models</h2>
      <p className="muted">Optional. Save an API key, switch the provider on, then choose its models for a role below. The provider bills you directly. Chat stays with local models.</p>
      {cloud.keys_unavailable && <p className="note">{cloud.keys_unavailable}</p>}
      {cloud.vendors.map((v) => <Vendor key={v.id} vendor={v} on={draft.vendors.includes(v.id)} locked={locked} saving={!cloud.keys_unavailable} reload={reload}
        toggle={(on) => set(on ? { ...draft, vendors: [...draft.vendors, v.id], share: false } : { ...draft, vendors: draft.vendors.filter((x) => x !== v.id) })} />)}
      {draft.vendors.length > 0 && <div className="field"><strong>Terms</strong><div className="stack">
        <label className="row"><input type="checkbox" disabled={locked} checked={draft.share} onChange={(e) => set({ ...draft, share: e.target.checked })} /><span>Send issue texts, source code, changes and test output to {names}</span></label>
        <div className="limits">
          <label><span className="small muted">Limit for one workflow, US dollars</span><input type="text" inputMode="decimal" disabled={locked} value={draft.workflow} onChange={(e) => set({ ...draft, workflow: e.target.value })} /></label>
          <label><span className="small muted">Limit for a month, US dollars</span><input type="text" inputMode="decimal" disabled={locked} value={draft.month} onChange={(e) => set({ ...draft, month: e.target.value })} /></label></div>
        <span className="faint small">Before each request its highest possible price is reserved. A request that could exceed a limit is not sent. Amounts follow the list prices shown here, so the provider's bill can differ. Spent this month: {usd(cloud.spent_month_microusd)}.</span></div></div>}
    </section>);
}

function Vendor({ vendor: v, on, locked, saving, toggle, reload }: { vendor: CloudVendor; on: boolean; locked: boolean; saving: boolean; toggle: (on: boolean) => void; reload: () => Promise<boolean> }) {
  const [key, setKey] = useState(""), [busy, setBusy] = useState(false), [said, say] = useState<{ ok: boolean; text: string } | null>(null);
  const run = async (work: () => Promise<{ ok: boolean; text: string }>) => {
    setBusy(true); say(null);
    try { const result = await work(); say(await reload() ? result : { ok: false, text: `${result.text} The page could not be read again. Reload it.` }); } catch (e) { say({ ok: false, text: e instanceof Error ? e.message : String(e) }); }
    setBusy(false);
  };
  const save = () => run(async () => { await api.saveKey(v.id, key); setKey(""); return { ok: true, text: "Key saved." }; });
  const test = () => run(async () => {
    const r = await api.testKey(v.id);
    if (!r.ok) return { ok: false, text: r.detail ?? `${v.name} did not accept the request.` };
    return { ok: true, text: r.missing.length ? `The key works. Not offered to it: ${r.missing.join(", ")}.` : "The key works. Nothing was charged." };
  });
  const off = locked || busy, inUse = on || v.enabled;
  return (
    <div className="field"><div><strong>{v.name}</strong><div className="faint small">{v.key === "saved" ? "Key saved" : v.key === "environment" ? `Key from ${v.variable}` : v.variable ? `${v.variable} is not set` : "No key"}</div></div>
      <div className="stack">
        {saving && !v.variable && <form className="row wrap" onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <input type="password" className="grow" autoComplete="off" spellCheck={false} aria-label={`${v.name}: API key`} placeholder={v.key ? "Replace the key" : `API key from ${v.keys_at}`} disabled={off} value={key} onChange={(e) => setKey(e.target.value)} />
          <button className="button" aria-label={`Save key for ${v.name}`} disabled={off || !key.trim()}>Save key</button></form>}
        {v.key && <div className="row wrap"><label className="row grow"><input type="checkbox" disabled={off} checked={on} onChange={(e) => toggle(e.target.checked)} /><span>Use {v.name}</span></label>
          <button className="button quiet" aria-label={`Test key for ${v.name}`} disabled={off} onClick={() => void test()}>Test key</button>
          {v.key === "saved" && <button className="button quiet" aria-label={`Remove key for ${v.name}`} disabled={off || inUse} title={inUse ? "Switch the provider off and save first" : undefined} onClick={() => void run(async () => { await api.removeKey(v.id); return { ok: true, text: "Key removed." }; })}>Remove key</button>}</div>}
        {!v.key && on && <label className="row"><input type="checkbox" disabled={off} checked onChange={() => toggle(false)} /><span>Use {v.name}. It cannot be used without a key.</span></label>}
        <span role="status" className={`small ${said?.ok ? "muted" : "warn"}`}>{said?.text ?? v.problem}</span>
        <details><summary className="small muted">Models and prices</summary><div className="table-wrap scroll"><table className="table"><thead><tr><th>Model</th><th>Input, per million tokens</th><th>Output, per million tokens</th></tr></thead>
          <tbody>{v.models.map((m) => <tr key={m.id}><td>{m.model}</td><td className="num">{usd(m.price?.input_microusd)}</td><td className="num">{usd(m.price?.output_microusd)}</td></tr>)}</tbody></table></div>
          <span className="faint small">List prices from {v.price_source}, read on {v.checked_on}.</span></details>
      </div></div>);
}
