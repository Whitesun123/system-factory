import { Check, ChevronRight, Copy } from "lucide-react";
import { lazy, memo, Suspense, useState, type ReactNode } from "react";
import { isReplay, useStore } from "./store";
import type { Activity } from "./lib/run";
import type { Diff, Run } from "./types";

const MarkdownBody = lazy(() => import("./markdown"));
export const Markdown = memo(({ children }: { children: string }) => (
  <Suspense fallback={<div className="md" style={{ whiteSpace: "pre-wrap" }}>{children}</div>}><MarkdownBody text={children} /></Suspense>));

export function CopyButton({ text }: { text: string }) {
  const [state, set] = useState<"idle" | "done" | "failed">("idle");
  const copy = () => navigator.clipboard.writeText(text).then(() => set("done"), () => set("failed")).finally(() => setTimeout(() => set("idle"), 1500));
  return (
    <button className="button quiet" style={{ height: 22, fontSize: 11 }} onClick={copy}>
      {state === "done" ? <Check size={12} /> : <Copy size={12} />}{state === "done" ? "Copied" : state === "failed" ? "Copy failed" : "Copy"}
    </button>);
}

export function CodeBlock({ title, text, children, diff }: { title: string; text: string; children: ReactNode; diff?: boolean }) {
  return (
    <div className="code"><header><span className="clip">{title}</span><CopyButton text={text} /></header>
      <pre className={`scroll${diff ? " is-diff" : ""}`} tabIndex={0}>{children}</pre></div>);
}

const lineKind = (line: string) =>
  line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff ") || line.startsWith("index ") ? "file"
    : line.startsWith("@@") ? "hunk" : line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : "";

export function DiffView({ diff }: { diff: Pick<Diff, "title" | "content" | "truncated"> }) {
  const lines = diff.content.replace(/\n$/, "").split("\n");
  const added = lines.filter((l) => lineKind(l) === "add").length, removed = lines.filter((l) => lineKind(l) === "del").length;
  return (
    <CodeBlock diff title={`${diff.title}  +${added} −${removed}${diff.truncated ? "  (shortened)" : ""}`} text={diff.content}>
      <span className="diff">{lines.map((l, i) => <span key={i} className={lineKind(l)}>{l || " "}</span>)}</span>
    </CodeBlock>);
}

export function Card({ title, note, dot, active, tone, open, children }: {
  title: ReactNode; note?: ReactNode; dot: string; active?: boolean; tone?: string; open?: boolean; children?: ReactNode }) {
  const [chosen, choose] = useState<boolean | null>(null); // the person's choice wins over the default
  const shown = chosen ?? open ?? false, style = `card ${tone ?? ""} ${active ? "active" : ""}`;
  const inner = <><Dot kind={dot} active={active} /><strong className="clip">{title}</strong><span className="grow" /><span className="muted small row">{note}</span></>;
  if (!children) return <div className={style}><div className="summary">{inner}</div></div>;
  return (
    <details className={style} open={shown}>
      <summary onClick={(e) => { e.preventDefault(); choose(!shown); }}><ChevronRight className="chevron" size={14} />{inner}</summary>
      {shown && <div className="body">{children}</div>}
    </details>);
}

export const Dot = ({ kind, active }: { kind: Activity | string; active?: boolean | undefined }) => <i className={`dot ${kind} ${active ? "active" : ""}`} aria-hidden />;

/** Says where the shown data comes from. */
export function OriginBadge({ run }: { run: Run | null }) {
  const mode = useStore((s) => s.mode), connection = useStore((s) => s.connection), replay = useStore((s) => isReplay(s, run));
  if (mode === "demo") return <span className="origin demo" title="Invented events and readings. No model, container or repository is used.">DEMONSTRATION · SYNTHETIC</span>;
  if (replay) return <span className="origin replay" title="Recorded events at their recorded times">REPLAY · RECORDED</span>;
  if (connection !== "live") return <span className="origin off">{connection === "connecting" ? "CONNECTING" : "DISCONNECTED · LAST KNOWN DATA"}</span>;
  if (run?.mode === "simulated") return <span className="origin simulated" title="Real tests and Git commits. The model answers are simulated.">LIVE · SIMULATED MODELS</span>;
  return <span className="origin live">LIVE</span>;
}
