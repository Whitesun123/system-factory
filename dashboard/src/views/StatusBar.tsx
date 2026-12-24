import { useFocus, useRunState, useTick } from "../lib/hooks";
import { count, duration, fixed, gib, NONE, usd, words } from "../lib/format";
import { isReplay, isStale, now, readingsFor, useStore } from "../store";

export function StatusBar() {
  useTick(1000);
  const s = useStore(), run = useFocus(), state = useRunState(run), r = readingsFor(s).at(-1), gpu = r?.gpus[0], stale = isStale(s), demo = s.mode === "demo";
  const replay = isReplay(s, run);
  const running = s.runs.filter((x) => x.state === "running" || x.state === "queued").length;
  const link = { live: "Connected", connecting: "Connecting", disconnected: "Disconnected" }[s.connection];
  const value = (n: number | null | undefined, unit: string) => (n == null ? NONE : `${fixed(n)}${unit}`);
  const ram = r?.ram_total_mib != null && r.ram_available_mib != null ? r.ram_total_mib - r.ram_available_mib : null;
  return (
    <footer className="statusbar num" aria-label="Status">
      <span className="row"><i className={`dot ${s.connection === "live" ? "ok" : "failed"}`} />{link}{stale && s.lastSeen !== null && <span className="warn">data from {duration(now() - s.lastSeen)} ago</span>}</span>
      {demo && <strong style={{ color: "var(--demo)" }}>Synthetic readings</strong>}
      {replay && <strong style={{ color: "var(--violet-text)" }}>This computer now, not the replay:</strong>}
      <span className={`row ${stale ? "stale" : ""}`} style={{ gap: 16 }}>
        <span>GPU <b>{value(gpu?.utilization_percent, "%")}</b></span><span>VRAM <b>{gpu?.vram_used_mib == null ? NONE : `${gib(gpu.vram_used_mib)}/${gib(gpu.vram_total_mib)} GiB`}</b></span>
        <span className="optional"><b>{value(gpu?.temperature_c, "°C")}</b></span><span className="optional"><b>{value(gpu?.power_watts, " W")}</b></span>
        <span>CPU <b>{value(r?.cpu_percent, "%")}</b></span><span>RAM <b>{ram === null ? NONE : `${gib(ram)}/${gib(r?.ram_total_mib)} GiB`}</b></span>
        {!demo && <span className="optional">Slot <b>{words(r?.slot?.state)}</b></span>}</span>
      <span className="push" />
      {run && state && <span className="row" style={{ gap: 16 }}><span className="clip" style={{ maxWidth: 260 }}>{demo ? "Demonstration" : `Workflow #${run.id}`}{replay ? " (replay)" : ""}: <b>{words(state.state)}</b></span>
        <span>Iteration <b>{state.iterations.length || NONE}{run.budget?.max_iterations ? `/${run.budget.max_iterations}` : ""}</b></span><span className="optional">Tests <b>{state.tests}</b></span><span className="optional">Tokens <b>{count(state.tokens)}{run.budget?.max_llm_tokens ? ` of ${count(run.budget.max_llm_tokens)}` : ""}</b></span>{run.cost && <span title="Spent and reserved, by list price">Cost <b>{usd(run.cost.microusd)}{run.cost.limit_microusd ? ` of ${usd(run.cost.limit_microusd)}` : ""}</b></span>}</span>}
      {!demo && <span><b>{running}</b> running</span>}
    </footer>);
}
