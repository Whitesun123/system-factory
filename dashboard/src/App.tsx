import { PanelLeft, PanelRight, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Group, Panel, Separator, useDefaultLayout } from "react-resizable-panels";
import { useReducedMotion, useRunState } from "./lib/hooks";
import { words } from "./lib/format";
import { LivePanel } from "./live/LivePanel";
import { focusedRun, setMode, start, tick, useStore } from "./store";
import { Center } from "./views/Center";
import { Benchmarks, Models, Providers, SettingsPage } from "./views/Pages";
import { Sidebar } from "./views/Sidebar";
import { StatusBar } from "./views/StatusBar";
import icon from "./icon.svg";

const PAGES = { models: Models, providers: Providers, benchmarks: Benchmarks, settings: SettingsPage };

/** Tells screen readers about the changes that matter, and nothing else. */
function Announcer() {
  const run = useStore(focusedRun), answering = useStore((s) => Object.keys(s.drafts).length > 0), state = useRunState(run);
  return <div className="visually-hidden" role="status">{run && state ? `${run.title}: ${state.state === "awaiting_approval" ? "your decision is needed" : words(state.state)}. ` : ""}{answering ? "The model is answering." : ""}</div>;
}

export function App() {
  const mode = useStore((s) => s.mode), page = useStore((s) => s.page), notice = useStore((s) => s.notice), reduced = useReducedMotion();
  const [left, setLeft] = useState(true), [right, setRight] = useState(true);
  const { defaultLayout, onLayoutChanged } = useDefaultLayout({ id: `sf-${innerWidth >= 2400 ? "wide" : "desk"}`, panelIds: [...(left ? ["side"] : []), "center", ...(right ? ["live"] : [])] });
  useEffect(start, []);
  useEffect(() => {
    let frame = requestAnimationFrame(function loop(t) { tick(t); frame = requestAnimationFrame(loop); });
    return () => cancelAnimationFrame(frame);
  }, []);
  const Other = page.kind in PAGES ? PAGES[page.kind as keyof typeof PAGES] : null;
  return (
    <div className="app" data-motion={reduced ? "reduced" : "full"}>
      <header className="topbar">
        <button className="icon-button" aria-label="Sidebar" aria-pressed={left} title="Show or hide the sidebar" onClick={() => setLeft(!left)}><PanelLeft size={16} /></button>
        <span className="brand"><img src={icon} width={22} height={22} alt="" />System Factory</span><span className="grow" />
        <div className="segmented" role="group" aria-label="Data shown"><button aria-pressed={mode === "live"} onClick={() => setMode("live")}>Live</button><button aria-pressed={mode === "demo"} onClick={() => setMode("demo")}>Demonstration</button></div>
        <button className="icon-button" aria-label="Live panel" aria-pressed={right} title="Show or hide the live panel" onClick={() => setRight(!right)}><PanelRight size={16} /></button>
      </header>
      <Group orientation="horizontal" {...(defaultLayout ? { defaultLayout } : {})} onLayoutChanged={onLayoutChanged}>
        {left && <><Panel id="side" defaultSize={innerWidth >= 2400 ? 320 : 264} minSize={210} maxSize={460} groupResizeBehavior="preserve-pixel-size"><Sidebar /></Panel><Separator className="handle" /></>}
        <Panel id="center" minSize={420}>{Other ? <Other /> : <Center />}</Panel>
        {right && <><Separator className="handle" /><Panel id="live" defaultSize={innerWidth >= 3000 ? "54%" : innerWidth >= 2400 ? "46%" : "41%"} minSize={340}><LivePanel /></Panel></>}
      </Group>
      <StatusBar /><Announcer />
      {notice && <div className="toast glass" role="alert"><span className="grow">{notice}</span><button className="icon-button" aria-label="Dismiss" onClick={() => useStore.setState({ notice: null })}><X size={14} /></button></div>}
    </div>);
}
