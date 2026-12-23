/** What can be said about one region at one moment. A value nobody reported is said to be missing. */
import { count, duration, fixed, words } from "../lib/format";
import { number, spanLabel, text, type RunState } from "../lib/run";
import type { ChatMessage, Run, Slot } from "../types";
import { sameModel, STATE_NAMES } from "./lifecycle";
import type { Moment } from "./moment";
import { REGIONS, regionOf, type RegionId } from "./regions";
import type { Shown } from "./signals";
import { ACTIVITY_NAMES } from "./tones";

export interface Draft { status: string; model: string | null; limit: number | null; since: number; first: number | null; pieces: number }
export interface Context { run: Run | null; state: RunState | null; slot: Slot | undefined; draft: Draft | undefined; answer: ChatMessage | undefined; recent: readonly Shown[] }
export interface Inspection { region: RegionId; title: string; active: boolean; rows: [name: string, value: string, missing: boolean][] }
const MISSING = "Not reported", LOST = "Not known, connection lost";

export function regionName(id: RegionId, run: Run | null): string {
  const reviewers = run?.agents.filter((a) => a.kind === "reviewer") ?? [], own = id === "review-a" ? reviewers[0] : id === "review-b" ? reviewers[1] : undefined;
  return own?.name ?? REGIONS.find((r) => r.id === id)!.name;
}

export function inspect(region: RegionId, m: Moment, given: Context): Inspection {
  const c = m.current ? given : { ...given, state: null, slot: undefined, draft: undefined }; // the last known state is not the present one
  const hold = m.holds.get(region), here = c.state?.agents.filter((a) => a.agent.iteration === null && regionOf(a.agent.id, c.run?.agents ?? []) === region) ?? [];
  const agent = here.find((a) => a.activity !== "idle" && a.agent.id !== "controller") ?? null, chat = region === "talk", span = agent?.current ?? null;
  const calls = c.state?.spans.filter((s) => s.kind === "call" && s.end !== null && s.end <= m.at && here.some((a) => a.agent.id === s.agent)) ?? [];
  const last = calls.at(-1), call = span?.kind === "call" ? span : null, busy = hold?.activity === "inference" || hold?.activity === "reviewing";
  const own = m.progress && (m.progress.agent ? regionOf(m.progress.agent, c.run?.agents ?? []) === region : (chat ? c.draft?.model : text(call?.detail.model)) === m.progress.model), p = busy && own ? m.progress : null;
  const event = c.recent.findLast((x) => x.signal.region === region || x.signal.from === region)?.signal;
  const rows: Inspection["rows"] = [], add = (name: string, value: string | null) => rows.push([name, value ?? MISSING, value === null]), now = (name: string, value: string) => rows.push(m.current ? [name, value, false] : [name, LOST, true]);

  now("Active agent", chat ? (c.draft ? "Chat" : "None") : agent?.agent.name ?? (region === "control" && c.slot?.state === "generating" ? "A request in the GPU slot" : "None"));
  now("Operation", chat ? (c.draft ? words(c.draft.status) : "None") : hold ? (span && span.kind !== "call" && span.kind !== "step" ? spanLabel(span) : ACTIVITY_NAMES[hold.activity]) : span ? spanLabel(span) : "None");
  if (region === "control") add("GPU slot", c.slot ? `${words(c.slot.state)}${c.slot.model ? `, ${c.slot.model}` : ""}` : null);
  const model = chat ? c.draft?.model ?? c.answer?.model : text(call?.detail.model) ?? text(last?.detail.model) ?? agent?.agent.model;
  const usesModel = chat || calls.length > 0 || call !== null || p !== null || region === "control";
  if (usesModel) add("Model", region === "control" ? (m.stage.model ? `${m.stage.model}: ${m.current ? "" : "last known as "}${STATE_NAMES[m.stage.state].toLowerCase()}` : "None confirmed") : model ? `${model}${sameModel({ provider: text(call?.detail.provider) ?? text(last?.detail.provider) ?? "", model }, m.stage) ? `: ${STATE_NAMES[m.stage.state].toLowerCase()}` : ""}` : null);
  if (usesModel && region !== "control") {
    const speed = p?.tokens_per_second ?? null, before = number(last?.detail.tokens_per_second);
    add("Tokens per second", speed !== null ? `${fixed(speed, 1)} now` : before !== null ? `${fixed(before, 1)} in the last answer` : null);
    const limit = p?.context_limit ?? number(call?.detail.context_limit) ?? c.draft?.limit ?? number(last?.detail.context_limit), used = p?.context_used ?? (chat ? c.answer?.input_tokens ?? null : number(last?.detail.input_tokens));
    add("Context used", used === null ? null : `${count(used)}${limit ? ` of ${count(limit)} (${fixed((used / limit) * 100, 1)}%)` : " tokens"}${p ? "" : ", last request"}`);
    if (chat && c.draft) add("Pieces received", String(c.draft.pieces));
  }
  const since = chat ? c.draft?.since : span?.start;
  now(call || chat ? "Request running for" : "Running for", since === undefined ? "Not running" : duration(Math.max(m.at - since, 0)));
  add("Last event", event ? event.title : "None yet");
  add("Source", event ? event.source : "None");
  return { region, title: regionName(region, c.run), active: hold !== undefined || agent !== null, rows };
}
