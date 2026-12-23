import { Activity, Cpu, GanttChart, Maximize2, Minimize2, Network } from "lucide-react";
import { Component, lazy, Suspense, useEffect, useState, type ReactNode } from "react";
import { OriginBadge } from "../components";
import { useFocus } from "../lib/hooks";
import { useStore, type LiveView } from "../store";
import type { Run } from "../types";
import { Hardware } from "./Hardware";
import { useRenderBudget } from "./quality";
import { Timeline } from "./Timeline";

const AgentNetwork = lazy(() => import("./AgentNetwork").then((m) => ({ default: m.AgentNetwork })));
const NeuralActivity = lazy(() => import("./NeuralActivity").then((m) => ({ default: m.NeuralActivity })));
const VIEWS = [["network", "Agents", Network], ["activity", "Activity", Activity], ["hardware", "Hardware", Cpu], ["timeline", "Timeline", GanttChart]] as const;

export function LivePanel() {
  const view = useStore((s) => s.view), run = useFocus(), budget = useRenderBudget(), [full, setFull] = useState(false);
  useEffect(() => {
    if (!full) return;
    const leave = (e: KeyboardEvent) => { if (e.key === "Escape") setFull(false); };
    addEventListener("keydown", leave);
    return () => removeEventListener("keydown", leave);
  }, [full]);
  const beside: LiveView[] = view === "network" || view === "activity" ? ["hardware", "timeline"] : ["network", view === "hardware" ? "timeline" : "hardware"];
  return (
    <section className={`live-panel ${full ? "full" : ""}`} aria-label="Live view">
      <div className="live-head">
        <div className="segmented" role="tablist" aria-label="Live views" onKeyDown={(e) => { const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0; if (step) { const next = VIEWS[(VIEWS.findIndex(([v]) => v === view) + step + VIEWS.length) % VIEWS.length]![0]; useStore.setState({ view: next }); document.getElementById(`tab-${next}`)?.focus(); } }}>{VIEWS.map(([id, name, Icon]) =>
          <button key={id} id={`tab-${id}`} role="tab" tabIndex={view === id ? 0 : -1} aria-controls="live-view" aria-selected={view === id} aria-label={name} title={name} onClick={() => useStore.setState({ view: id })}><Icon size={14} /><span>{name}</span></button>)}</div>
        <span className="grow" /><OriginBadge run={run} />
        <button className="icon-button" aria-label={full ? "Leave full screen" : "Full screen"} title={full ? "Leave full screen (Esc)" : "Full screen"} onClick={() => setFull(!full)}>{full ? <Minimize2 size={15} /> : <Maximize2 size={15} />}</button>
      </div>
      <div className={`live-body ${full && view === "activity" ? "" : "split"}`}>
        <div className="view" id="live-view" role="tabpanel" aria-labelledby={`tab-${view}`}><Guard key={view}><View view={view} run={run} /></Guard></div>
        {!(full && view === "activity") && <Beside views={beside} run={run} />}
      </div>
      {budget.reason && (view === "network" || view === "activity") && <p className="faint small" style={{ padding: "4px 12px", borderTop: "1px solid var(--line)" }}>{budget.reason}</p>}
    </section>);
}

/** Two more views when the panel is very wide. They are not mounted, so cost nothing, when it is not. */
function Beside({ views, run }: { views: LiveView[]; run: Run | null }) {
  const [wide, setWide] = useState(false), [el, ref] = useState<HTMLElement | null>(null);
  useEffect(() => {
    const parent = el?.parentElement;
    if (!parent) return;
    const watch = new ResizeObserver(() => setWide(parent.clientWidth >= 1100));
    watch.observe(parent);
    return () => watch.disconnect();
  }, [el]);
  return <aside className="companion" ref={ref}>{wide && views.map((v) => <div className="view" key={v}><Guard><View view={v} run={run} /></Guard></div>)}</aside>;
}

function View({ view, run }: { view: LiveView; run: Run | null }) {
  if (view === "hardware") return <Hardware run={run} />;
  if (view === "activity") return <Suspense fallback={null}><NeuralActivity run={run} /></Suspense>;
  if (!run) return <div className="stage" style={{ display: "grid" }}><div className="empty"><h2>No workflow yet</h2><p>Start one and its agents appear here as they begin work.</p></div></div>;
  return view === "network" ? <Suspense fallback={null}><AgentNetwork run={run} /></Suspense> : <Timeline run={run} />;
}

class Guard extends Component<{ children: ReactNode }, { error: string | null }> {
  override state = { error: null };
  static getDerivedStateFromError(e: unknown) { return { error: e instanceof Error ? e.message : String(e) }; }
  override render() { return this.state.error ? <div className="empty"><h2>This view stopped</h2><p>{this.state.error}</p><button className="button" onClick={() => this.setState({ error: null })}>Try again</button></div> : this.props.children; }
}
