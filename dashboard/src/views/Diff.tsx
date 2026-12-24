import { ArrowLeft, Columns2, Rows2 } from "lucide-react";
import { useEffect, useMemo, useRef } from "react";
import { CopyButton } from "../components";
import { locate, parseDiff, rows, type FileDiff, type Line, type Place } from "../lib/diff";
import { NARROW, useMedia } from "../lib/hooks";
import { setSettings, useStore } from "../store";
import type { Diff } from "../types";

/** What a finding or a check points at in this change. `of` changes with every request to show it. */
export interface Mark { file: string | null; line: number | null; title: string; back: string; onBack: () => void; of: object }
const SIGNS: Partial<Record<Line["kind"], string>> = { add: "+", del: "−" };

export function DiffView({ diff, mark }: { diff: Pick<Diff, "title" | "content" | "truncated">; mark?: Mark | null }) {
  const files = useMemo(() => parseDiff(diff.content), [diff.content]), narrow = useMedia(NARROW);
  const split = useStore((s) => s.settings.diff) === "split" && !narrow;
  const added = files.reduce((n, f) => n + f.added, 0), removed = files.reduce((n, f) => n + f.removed, 0);
  const place = mark ? locate(files, mark.file, mark.line) : null, box = useRef<HTMLDivElement>(null), of = mark?.of;
  useEffect(() => { if (of) box.current?.querySelector(".marked")?.scrollIntoView({ block: "center" }); }, [of, split]);
  const jump = (path: string) => box.current?.querySelector(`[data-file="${CSS.escape(path)}"]`)?.scrollIntoView({ block: "nearest" });
  return (
    <div className="code"><header><span className="clip">{diff.title} <span className="num">+{added} −{removed}</span>{diff.truncated && " (shortened)"}</span>
      <span className="row">{!narrow && <span className="segmented mini" role="group" aria-label="Layout of the change">
        <button aria-pressed={!split} aria-label="One column" title="One column" onClick={() => setSettings({ diff: "unified" })}><Rows2 size={12} /></button>
        <button aria-pressed={split} aria-label="Side by side" title="Side by side" onClick={() => setSettings({ diff: "split" })}><Columns2 size={12} /></button></span>}<CopyButton text={diff.content} /></span></header>
      {mark && <Banner mark={mark} place={place} gone={files.some((f) => f.path === mark.file)} />}
      {files.length > 1 && <div className="diff-list">{files.map((f) => <button key={f.path} className="tag" onClick={() => jump(f.path)}>{f.path} <span className="num">+{f.added} −{f.removed}</span></button>)}</div>}
      <div className="diff-box scroll" ref={box} tabIndex={0} role="region" aria-label={diff.title}>{files.map((f, i) => <File key={`${f.path}-${i}`} file={f} split={split} place={place?.file === f.path ? place : null} />)}</div></div>);
}

function Banner({ mark, place, gone }: { mark: Mark; place: Place | null; gone: boolean }) {
  const back = useRef<HTMLButtonElement>(null);
  useEffect(() => { back.current?.focus({ preventScroll: true }); }, [mark.of]);
  const where = !place ? `${mark.file ?? "This place"} ${gone ? "has no lines left after this change." : "is not part of this change."}` : place.exact ? `${place.file}, line ${mark.line}`
    : mark.line === null ? place.file : `${place.file}: line ${mark.line} is not shown in this change; the nearest line is marked`;
  return <div className="pin"><span className="grow"><strong>{mark.title}</strong> <span className="faint small">{where}</span></span><button ref={back} className="button" onClick={mark.onBack}><ArrowLeft size={13} />{mark.back}</button></div>;
}

function File({ file, split, place }: { file: FileDiff; split: boolean; place: Place | null }) {
  const body = file.lines.filter((l) => l.kind !== "file"), marked = place?.line ?? null;
  return (
    <section data-file={file.path}><h4 className="mono">{file.path}{/^tests?\//.test(file.path) && <span className="tag">Test</span>}</h4>
      {split ? <Split lines={body} marked={marked} /> : <pre className="diff">{body.map((l, i) => <Unified key={i} l={l} marked={l === marked} />)}</pre>}</section>);
}

function Unified({ l, marked }: { l: Line; marked: boolean }) {
  if (l.kind === "hunk" || l.kind === "note") return <span className={`line ${l.kind}`}><i /><i /><i /><span>{l.text}</span></span>;
  return <span className={`line ${l.kind} ${marked ? "marked" : ""}`}><i>{l.before}</i><i>{l.after}</i><i>{SIGNS[l.kind]}</i><span>{l.text || " "}{marked && <Here />}</span></span>;
}
const Here = () => <span className="visually-hidden"> (marked line)</span>;

/** Two columns that scroll sideways on their own. Every row is one line high, so the columns stay level. */
function Split({ lines, marked }: { lines: Line[]; marked: Line | null }) {
  const pairs = useMemo(() => rows(lines), [lines]);
  return <div className="split">{(["left", "right"] as const).map((side) => (
    <pre key={side} className="diff scroll" tabIndex={0} role="group" aria-label={side === "left" ? "Before" : "After"}>{pairs.map((r, i) => {
      if ("full" in r) return <span key={i} className={`line half ${r.full.kind}`}><i /><i /><span>{side === "left" || r.full.kind === "note" ? r.full.text : " "}</span></span>;
      const l = r[side];
      if (!l) return <span key={i} className="line half blank"><i /><i /><span> </span></span>;
      const here = l === marked && side === "right";
      return <span key={i} className={`line half ${l.kind} ${here ? "marked" : ""}`}><i>{side === "left" ? l.before : l.after}</i><i>{SIGNS[l.kind]}</i><span>{l.text || " "}{here && <Here />}</span></span>;
    })}</pre>))}</div>;
}
