import { ArrowLeft, PanelLeft, PanelRight, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Group, Panel, Separator, useDefaultLayout } from "react-resizable-panels";
import { DRAWER, NARROW, useMedia, useReducedMotion, useRunState, useTheme } from "./lib/hooks";
import { words } from "./lib/format";
import { onProject } from "./lib/host";
import { LivePanel } from "./live/LivePanel";
import { focusedRun, projectChanged, setMode, start, tick, useStore } from "./store";
import { Center } from "./views/Center";
import { Configuration } from "./views/Configuration";
import { Evaluations } from "./views/Evaluations";
import { Models, Providers, SettingsPage } from "./views/Pages";
import { Sidebar } from "./views/Sidebar";
import { StatusBar } from "./views/StatusBar";
import icon from "./icon.svg";

const PAGES = { models: Models, providers: Providers, configuration: Configuration, evaluations: Evaluations, settings: SettingsPage };

/** Tells screen readers about the changes that matter, and nothing else. */
function Announcer() {
  const run = useStore(focusedRun), answering = useStore((s) => Object.keys(s.drafts).length > 0), state = useRunState(run);
  return <div className="visually-hidden" role="status">{run && state ? `${run.title}: ${state.state === "awaiting_approval" ? "your decision is needed" : words(state.state)}. ` : ""}{answering ? "The model is answering." : ""}</div>;
}

/** The live panel over the page, for windows too narrow to hold both. Escape or a click beside it closes it. */
function Drawer() {
  const box = useRef<HTMLDivElement>(null), close = () => useStore.setState({ drawer: false });
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    box.current?.focus();
    const key = (e: KeyboardEvent) => { if (e.key === "Escape" && !document.querySelector(".live-panel.full")) close(); };
    addEventListener("keydown", key);
    return () => { removeEventListener("keydown", key); before?.focus(); };
  }, []);
  return <><div className="scrim" onClick={close} /><div className="drawer" ref={box} tabIndex={-1} role="dialog" aria-label="Live panel"><LivePanel /></div></>;
}

export function App() {
  const compact = useMedia(DRAWER), narrow = useMedia(NARROW), list = useStore((s) => s.list), drawer = useStore((s) => s.drawer);
  useTheme();
  const mode = useStore((s) => s.mode), page = useStore((s) => s.page), notice = useStore((s) => s.notice), reduced = useReducedMotion();
  const [wantLeft, setLeft] = useState(true), [wantRight, setRight] = useState(true), left = wantLeft && !narrow, right = wantRight && !compact;
  const { defaultLayout, onLayoutChanged } = useDefaultLayout({ id: `sf-${compact ? "tablet" : innerWidth >= 2400 ? "wide" : "desk"}`, panelIds: [...(left ? ["side"] : []), "center", ...(right ? ["live"] : [])] });
  useEffect(start, []);
  useEffect(() => onProject((id) => void projectChanged(id)), []);
  useEffect(() => {
    let frame = requestAnimationFrame(function loop(t) { tick(t); frame = requestAnimationFrame(loop); });
    return () => cancelAnimationFrame(frame);
  }, []);
  const Other = page.kind in PAGES ? PAGES[page.kind as keyof typeof PAGES] : null;
  return (
    <div className="app" data-motion={reduced ? "reduced" : "full"}>
      <header className="topbar">
        {narrow ? <button className="icon-button" aria-label={list ? "Back to the page" : "Back to the list"} title={list ? "Back to the page" : "Back to the list"} onClick={() => useStore.setState({ list: !list })}>{list ? <X size={16} /> : <ArrowLeft size={16} />}</button>
          : <button className="icon-button" aria-label="Sidebar" aria-pressed={left} title="Show or hide the sidebar" onClick={() => setLeft(!left)}><PanelLeft size={16} /></button>}
        <span className="brand"><img src={icon} width={22} height={22} alt="" />System Factory</span><span className="grow" />
        <div className="segmented" role="group" aria-label="Data shown"><button aria-pressed={mode === "live"} onClick={() => setMode("live")}>Live</button><button aria-pressed={mode === "demo"} onClick={() => setMode("demo")}>Demonstration</button></div>
        <button className="icon-button" aria-label="Live panel" aria-pressed={compact ? drawer : right} title="Show or hide the live panel" onClick={() => (compact ? useStore.setState({ drawer: !drawer }) : setRight(!right))}><PanelRight size={16} /></button>
      </header>
      {narrow && list && <Sidebar />}
      {/* stays in place under the list, so that text being written is kept; the drawer takes the keyboard while it is open */}
      <div className="body" hidden={narrow && list} inert={compact && drawer}><Group orientation="horizontal" {...(defaultLayout ? { defaultLayout } : {})} onLayoutChanged={onLayoutChanged}>
        {left && <><Panel id="side" defaultSize={innerWidth >= 2400 ? 320 : 264} minSize={210} maxSize={460} groupResizeBehavior="preserve-pixel-size"><Sidebar /></Panel><Separator className="handle" /></>}
        <Panel id="center" minSize={narrow ? 0 : 420}>{Other ? <Other /> : <Center />}</Panel>
        {right && <><Separator className="handle" /><Panel id="live" defaultSize={innerWidth >= 3000 ? "54%" : innerWidth >= 2400 ? "46%" : "41%"} minSize={340}><LivePanel /></Panel></>}
      </Group></div>
      {compact && drawer && <Drawer />}
      <StatusBar /><Announcer />
      {notice && <div className="toast glass" role="alert"><span className="grow">{notice}</span><button className="icon-button" aria-label="Dismiss" onClick={() => useStore.setState({ notice: null })}><X size={14} /></button></div>}
    </div>);
}
